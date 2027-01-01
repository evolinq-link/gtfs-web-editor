"""Dataset 管理（API 設計 5-1）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload

from app.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.gtfs.spec import profile_for_version
from app.logging import get_logger
from app.models.dataset import (
    EXPORT_TARGET_SPECS,
    GTFS_JP_VERSIONS,
    VALIDATION_PROFILES,
    Dataset,
    DatasetFile,
)
from app.models.project_member import ProjectMember
from app.models.user import User
from app.repositories.gtfs_purge import clear_gtfs_data
from app.repositories.pagination import Page, paginate
from app.security.permissions import Permission
from app.services import audit_service
from app.services.optimistic_lock import check_version

logger = get_logger(__name__)

SORTABLE_COLUMNS = frozenset({"name", "created_at", "updated_at", "imported_at"})

# 編集を許さない状態（API 設計 1-5）
BUSY_STATUSES = frozenset({"importing"})


def get_dataset(session: Session, dataset_id: int) -> Dataset:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise NotFoundError("Dataset が見つかりません。")
    return dataset


def ensure_editable(dataset: Dataset) -> None:
    """編集可否を状態から判定する（API 設計 1-5）。

    権限があっても状態で不可な場合は 409 にする。UI は無効化して理由を
    表示する（「なぜ今できないのか」が分かる必要がある / UI 設計 1-5）。
    """
    if dataset.status in BUSY_STATUSES:
        raise ConflictError(
            "取り込み処理中のため編集できません。",
            code="DATASET_BUSY",
            details={"status": dataset.status},
        )
    if dataset.status == "archived":
        raise ConflictError(
            "アーカイブ済みの Dataset です。編集するには復帰させてください。",
            code="DATASET_ARCHIVED",
            details={"status": dataset.status},
        )
    if dataset.is_readonly:
        raise ConflictError(
            "読み取り専用に設定されています。",
            code="DATASET_READONLY",
            details={"is_readonly": True},
        )


def list_datasets(
    session: Session,
    *,
    user: User,
    page: int,
    page_size: int,
    project_id: int | None = None,
    status: str | None = None,
    gtfs_jp_version: str | None = None,
    keyword: str | None = None,
    sort: str = "-updated_at",
) -> Page[Dataset]:
    if sort.lstrip("-") not in SORTABLE_COLUMNS:
        allowed = ", ".join(sorted(SORTABLE_COLUMNS))
        raise ValidationError(
            f"sort に指定できるのは {allowed} です。",
            code="INVALID_SORT_FIELD",
            http_status=400,
            details=[{"field": "sort", "code": "NOT_SORTABLE", "message": f"不正な列: {sort}"}],
        )

    statement: Select[tuple[Dataset]] = select(Dataset).options(
        joinedload(Dataset.project), joinedload(Dataset.creator)
    )

    # **複数事業者対応。** システム管理者も含めて、所属する Project の
    # Dataset だけに絞る（直接 GET は 404 なのに、一覧には他事業者の名前が
    # 出る、という抜けを防ぐ）。行ごとの Python チェックではなく SQL の
    # 段階で絞る（N+1 を避けるため）。
    statement = statement.where(
        Dataset.project_id.in_(
            select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
        )
    )

    if project_id is not None:
        statement = statement.where(Dataset.project_id == project_id)
    if status is not None:
        statement = statement.where(Dataset.status == status)
    if gtfs_jp_version is not None:
        statement = statement.where(Dataset.gtfs_jp_version == gtfs_jp_version)
    if keyword:
        pattern = f"%{keyword}%"
        statement = statement.where(
            Dataset.name.ilike(pattern) | Dataset.description.ilike(pattern)
        )

    columns = {
        "name": Dataset.name,
        "created_at": Dataset.created_at,
        "updated_at": Dataset.updated_at,
        "imported_at": Dataset.imported_at,
    }
    descending = sort.startswith("-")
    column = columns[sort.lstrip("-")]
    statement = statement.order_by(column.desc() if descending else column.asc())

    return paginate(session, statement, page=page, page_size=page_size, count=True)


def create_dataset(
    session: Session,
    *,
    project_id: int,
    name: str,
    description: str | None,
    actor: User,
    revision_role: str | None = None,
) -> Dataset:
    # **`project_id` は body から来るので、パスパラメータの依存関係
    # （`require_project_permission`）には乗らない。** ここで明示的に確認する
    # （`tests/test_authorization_boundary.py` の許可リストにこの関数を明記）。
    # 遅延 import: `project_scope` は `dataset_service` を参照するため
    # （`get_accessible_dataset` 用）、モジュール先頭で相互 import すると
    # 循環になる（`app/api/deps.py::get_auth_context` の `auth_service` と同じ理由）。
    from app.security import project_scope

    project = project_scope.get_accessible_project(session, project_id, user=actor)
    if not project_scope.has_project_permission(
        session, user=actor, project_id=project.id, permission=Permission.MANAGE_DATASETS
    ):
        raise ForbiddenError(
            "この操作を行う権限がありません。",
            details={"required_permission": Permission.MANAGE_DATASETS.value},
        )

    existing = session.scalars(
        select(Dataset).where(
            Dataset.project_id == project_id, func.lower(Dataset.name) == name.lower()
        )
    ).first()
    if existing is not None:
        raise ConflictError(
            "同じ名前の Dataset が既にあります。",
            code="DUPLICATE_DATASET_NAME",
            details={"field": "name", "conflicting_dataset_id": existing.id},
        )

    dataset = Dataset(
        project_id=project_id,
        name=name,
        description=description,
        source_type="upload",
        status="created",
        revision_role=revision_role,
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(dataset)
    session.flush()

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        dataset=dataset,
        entity_type="datasets",
        entity_id=dataset.id,
        summary=f"Dataset「{name}」を作成",
    )

    return dataset


def update_dataset(
    session: Session,
    *,
    dataset_id: int,
    version: int,
    actor: User,
    name: str | None = None,
    description: str | None = None,
    is_readonly: bool | None = None,
    revision_role: str | None = None,
    clear_revision_role: bool = False,
) -> Dataset:
    dataset = get_dataset(session, dataset_id)
    check_version(
        entity=dataset,
        expected_version=version,
        entity_name="Dataset",
        current=snapshot(dataset),
    )

    before_snapshot = _editable_snapshot(dataset)
    if name is not None and name.lower() != dataset.name.lower():
        existing = session.scalars(
            select(Dataset).where(
                Dataset.project_id == dataset.project_id,
                func.lower(Dataset.name) == name.lower(),
                Dataset.id != dataset.id,
            )
        ).first()
        if existing is not None:
            raise ConflictError(
                "同じ名前の Dataset が既にあります。",
                code="DUPLICATE_DATASET_NAME",
                details={"field": "name", "conflicting_dataset_id": existing.id},
            )
        dataset.name = name

    if description is not None:
        dataset.description = description
    if is_readonly is not None:
        dataset.is_readonly = is_readonly
    # **クリアは別フラグで受ける。** `revision_role: None` だけでは
    # 「変更しない」と区別できない（他の Optional 列と同じ規則）
    if clear_revision_role:
        dataset.revision_role = None
    elif revision_role is not None:
        dataset.revision_role = revision_role

    dataset.updated_by = actor.id
    session.flush()

    before, after = audit_service.changed_fields(before_snapshot, _editable_snapshot(dataset))
    if after:
        audit_service.record(
            session,
            action="UPDATE",
            actor=actor,
            dataset=dataset,
            entity_type="datasets",
            entity_id=dataset.id,
            summary=f"Dataset「{dataset.name}」の設定を変更",
            before=before,
            after=after,
        )
    return dataset


def update_spec_settings(
    session: Session,
    *,
    dataset_id: int,
    version: int,
    actor: User,
    gtfs_jp_version: str | None = None,
    validation_profile: str | None = None,
    export_target_spec: str | None = None,
    fare_attributes_exempt: bool | None = None,
) -> tuple[Dataset, bool]:
    """版・プロファイル・Export 対象を変える（設計書 A-5-6）。

    **自動で再 Validation はしない。** プロファイル変更は数百万行の再検査を
    意味するため、`revalidation_recommended` を返して利用者に実行判断を委ねる。
    旧版 → 第4.0版の移行作業はこのフラグを見て「再検証」ボタンを出す流れになる。
    """
    dataset = get_dataset(session, dataset_id)
    check_version(
        entity=dataset,
        expected_version=version,
        entity_name="Dataset",
        current=snapshot(dataset),
    )

    if gtfs_jp_version is not None and gtfs_jp_version not in GTFS_JP_VERSIONS:
        raise ValidationError(f"gtfs_jp_version は {', '.join(GTFS_JP_VERSIONS)} のいずれかです。")
    if validation_profile is not None and validation_profile not in VALIDATION_PROFILES:
        raise ValidationError(
            f"validation_profile は {', '.join(VALIDATION_PROFILES)} のいずれかです。"
        )
    if export_target_spec is not None and export_target_spec not in EXPORT_TARGET_SPECS:
        raise ValidationError(
            f"export_target_spec は {', '.join(EXPORT_TARGET_SPECS)} のいずれかです。"
        )

    previous_profile = dataset.validation_profile
    previous_fare_attributes_exempt = dataset.fare_attributes_exempt

    if gtfs_jp_version is not None:
        dataset.gtfs_jp_version = gtfs_jp_version
        if validation_profile is None:
            dataset.validation_profile = profile_for_version(gtfs_jp_version)
    if validation_profile is not None:
        dataset.validation_profile = validation_profile
    if export_target_spec is not None:
        dataset.export_target_spec = export_target_spec
    if fare_attributes_exempt is not None:
        dataset.fare_attributes_exempt = fare_attributes_exempt

    dataset.updated_by = actor.id
    session.flush()

    revalidation_recommended = (
        dataset.validation_profile != previous_profile
        or dataset.fare_attributes_exempt != previous_fare_attributes_exempt
    )

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        dataset=dataset,
        entity_type="datasets",
        entity_id=dataset.id,
        summary="仕様の版・検証プロファイル・出力対象を変更",
        before={
            "validation_profile": previous_profile,
            "fare_attributes_exempt": previous_fare_attributes_exempt,
        },
        after={
            "gtfs_jp_version": dataset.gtfs_jp_version,
            "validation_profile": dataset.validation_profile,
            "export_target_spec": dataset.export_target_spec,
            "fare_attributes_exempt": dataset.fare_attributes_exempt,
        },
    )

    return dataset, revalidation_recommended


def delete_dataset(session: Session, *, dataset_id: int, version: int, actor: User) -> None:
    dataset = get_dataset(session, dataset_id)
    check_version(
        entity=dataset,
        expected_version=version,
        entity_name="Dataset",
        current=snapshot(dataset),
    )

    if dataset.status in BUSY_STATUSES:
        # 取り込み中の Dataset を消すと、Worker が消えた行を書き続ける
        raise ConflictError(
            "取り込み中の Dataset は削除できません。完了か中止を待ってください。",
            code="DATASET_BUSY",
            details={"dataset_id": dataset.id, "status": dataset.status},
        )

    row_counts = dict(dataset.row_counts or {})

    # 監査ログは Dataset 削除後も残す（dataset_id は SET NULL / 設計書 E-7）
    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        dataset=dataset,
        entity_type="datasets",
        entity_id=dataset.id,
        summary=f"Dataset「{dataset.name}」を削除（取り込み済みの GTFS データも消える）",
        before=snapshot(dataset),
        after={"deleted_row_counts": row_counts},
    )

    # **配下の GTFS データを子から親の順に消してから** Dataset を消す。
    # `datasets` の CASCADE だけに任せると、兄弟テーブル間の RESTRICT
    # （`stop_times.stop_pk → stops.pk`）が同じ文の中で先に検査され、
    # 削除が失敗する（詳細は repositories/gtfs_purge.py）。
    clear_gtfs_data(session, dataset_id)

    session.delete(dataset)
    session.flush()

    logger.info(
        "dataset deleted",
        extra={"extra_fields": {"dataset_id": dataset_id, "actor_id": actor.id}},
    )


def list_files(session: Session, dataset_id: int) -> list[DatasetFile]:
    get_dataset(session, dataset_id)
    return list(
        session.scalars(
            select(DatasetFile)
            .where(DatasetFile.dataset_id == dataset_id)
            .order_by(DatasetFile.filename)
        ).all()
    )


def _editable_snapshot(dataset: Dataset) -> dict[str, Any]:
    """`update_dataset` が変える項目だけ。"""
    return {
        "name": dataset.name,
        "description": dataset.description,
        "is_readonly": dataset.is_readonly,
        "revision_role": dataset.revision_role,
    }


def snapshot(dataset: Dataset) -> dict[str, Any]:
    """409 の `details.current` と監査ログに載せる現在値。"""
    return {
        "id": dataset.id,
        "name": dataset.name,
        "description": dataset.description,
        "status": dataset.status,
        "gtfs_jp_version": dataset.gtfs_jp_version,
        "validation_profile": dataset.validation_profile,
        "export_target_spec": dataset.export_target_spec,
        "is_readonly": dataset.is_readonly,
        "revision_role": dataset.revision_role,
        "version": dataset.version,
    }
