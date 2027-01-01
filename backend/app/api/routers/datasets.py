"""Dataset エンドポイント（API 設計 5-1）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentAuth,
    DbSession,
    RequireDatasetAccess,
    RequireDatasetEditGtfs,
    RequireDatasetExport,
    RequireDatasetManageDatasets,
)
from app.api.schemas.dataset import (
    DatasetCopyRequest,
    DatasetCopyResponse,
    DatasetCreate,
    DatasetFileRead,
    DatasetRead,
    DatasetSpecResponse,
    DatasetSpecUpdate,
    DatasetSummary,
    DatasetUpdate,
    ExportRead,
    ExportRequest,
    JobRead,
    ValidationSummary,
)
from app.api.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.api.schemas.project import PlanFeatureFlags, ProjectPermissionFlags
from app.errors import ForbiddenError
from app.integrations.storage import get_file_store
from app.jobs.tasks import export_gtfs_zip
from app.logging import get_logger
from app.models.dataset import Dataset
from app.models.operations import Job
from app.models.user import User
from app.security import plan_features as plan_features_module
from app.security import project_scope
from app.services import (
    dataset_copy_service,
    dataset_service,
    export_service,
    job_service,
    validation_service,
)

router = APIRouter(prefix="/api/datasets", tags=["datasets"])
logger = get_logger(__name__)


def _read_with_permissions(session: Session, dataset: Dataset, *, user: User) -> DatasetRead:
    flags = project_scope.project_permission_flags(
        session, user=user, project_id=dataset.project_id
    )
    read = DatasetRead.model_validate(dataset)
    read.permissions = ProjectPermissionFlags(**flags)
    # `dataset.project` は一覧でも joinedload 済み(既に `project` フィールドの
    # ためにロードしている)なので、ここでの追加 SELECT は発生しない。
    read.plan_features = PlanFeatureFlags(
        **plan_features_module.plan_feature_flags(dataset.project, user=user)
    )
    return read


@router.get("", response_model=PageResponse[DatasetRead], summary="Dataset 一覧")
def list_datasets(
    auth: CurrentAuth,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
    project_id: int | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    gtfs_jp_version: str | None = None,
    q: str | None = Query(default=None, description="name / description の部分一致"),
    sort: str = Query(default="-updated_at"),
) -> PageResponse[DatasetRead]:
    result = dataset_service.list_datasets(
        db,
        user=auth.user,
        page=page,
        page_size=page_size,
        project_id=project_id,
        status=status_filter,
        gtfs_jp_version=gtfs_jp_version,
        keyword=q,
        sort=sort,
    )
    # 行ごとに実効権限を問い合わせず(N+1)、所属 Project ぶんを 1 回でまとめて引く
    flags_by_project = project_scope.bulk_project_permission_flags(
        db, user=auth.user, project_ids=[item.project_id for item in result.items]
    )
    response = to_page_response(result, DatasetRead)
    for read, dataset in zip(response.items, result.items, strict=True):
        read.permissions = ProjectPermissionFlags(**flags_by_project[dataset.project_id])
        # `dataset.project` は `project` フィールドのため既に joinedload 済み
        read.plan_features = PlanFeatureFlags(
            **plan_features_module.plan_feature_flags(dataset.project, user=auth.user)
        )
    return response


@router.post(
    "",
    response_model=DatasetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Dataset 作成（空の器）",
)
def create_dataset(
    payload: DatasetCreate,
    auth: CurrentAuth,
    db: DbSession,
    response: Response,
) -> DatasetRead:
    # **`project_id` は body にある（パスパラメータではない）。** `RequireDatasetXxx`
    # はパスパラメータからしか解決できないため、権限チェックは
    # `dataset_service.create_dataset` の中で行う（MANAGE_DATASETS・Project 単位）。
    dataset = dataset_service.create_dataset(
        db,
        project_id=payload.project_id,
        name=payload.name,
        description=payload.description,
        actor=auth.user,
        revision_role=payload.revision_role,
    )
    response.headers["Location"] = f"/api/datasets/{dataset.id}"
    return _read_with_permissions(db, dataset, user=auth.user)


@router.get("/{dataset_id}", response_model=DatasetRead, summary="Dataset 取得")
def get_dataset(dataset: RequireDatasetAccess, auth: CurrentAuth, db: DbSession) -> DatasetRead:
    return _read_with_permissions(db, dataset, user=auth.user)


@router.get(
    "/{dataset_id}/summary",
    response_model=DatasetSummary,
    summary="Dataset Detail 画面用の集約",
)
def get_summary(dataset: RequireDatasetAccess, auth: CurrentAuth, db: DbSession) -> DatasetSummary:
    run = validation_service.latest_run(db, dataset.id)

    running = db.scalars(
        select(Job)
        .where(Job.dataset_id == dataset.id, Job.status.in_(("queued", "running")))
        .order_by(Job.queued_at.desc())
    ).all()

    return DatasetSummary(
        dataset=_read_with_permissions(db, dataset, user=auth.user),
        row_counts=dict(dataset.row_counts),
        validation=ValidationSummary(
            latest_run_id=run.id if run else None,
            profile=run.profile if run else None,
            finished_at=run.finished_at if run else None,
            error_count=run.error_count if run else 0,
            warning_count=run.warning_count if run else 0,
            info_count=run.info_count if run else 0,
            truncated=bool(run and run.truncated_codes),
        ),
        # 原本が無いと Tier D のファイルを Export できない（設計書 D-15）。
        # フロントが事前に警告できるよう返す。
        original_available=get_file_store().exists(dataset.original_file_path),
        running_jobs=[JobRead.model_validate(job) for job in running],
    )


@router.patch("/{dataset_id}", response_model=DatasetRead, summary="Dataset 更新")
def update_dataset(
    payload: DatasetUpdate, dataset: RequireDatasetEditGtfs, auth: CurrentAuth, db: DbSession
) -> DatasetRead:
    dataset = dataset_service.update_dataset(
        db,
        dataset_id=dataset.id,
        version=payload.version,
        actor=auth.user,
        name=payload.name,
        description=payload.description,
        is_readonly=payload.is_readonly,
        revision_role=payload.revision_role,
        clear_revision_role=payload.clear_revision_role,
    )
    return _read_with_permissions(db, dataset, user=auth.user)


@router.patch(
    "/{dataset_id}/spec",
    response_model=DatasetSpecResponse,
    summary="仕様の版・検証プロファイル・出力対象を変更",
    description=(
        "版が混在する前提のため、これが主たる制御になる（設計書 A-5-6）。"
        "**プロファイルを変えても自動で再検証はしない。** "
        "`revalidation_recommended` を見て利用者が実行を判断する。"
    ),
)
def update_spec(
    payload: DatasetSpecUpdate, dataset: RequireDatasetEditGtfs, auth: CurrentAuth, db: DbSession
) -> DatasetSpecResponse:
    dataset, recommended = dataset_service.update_spec_settings(
        db,
        dataset_id=dataset.id,
        version=payload.version,
        actor=auth.user,
        gtfs_jp_version=payload.gtfs_jp_version,
        validation_profile=payload.validation_profile,
        export_target_spec=payload.export_target_spec,
        fare_attributes_exempt=payload.fare_attributes_exempt,
    )
    return DatasetSpecResponse(
        dataset=_read_with_permissions(db, dataset, user=auth.user),
        revalidation_recommended=recommended,
    )


@router.get(
    "/{dataset_id}/files",
    response_model=list[DatasetFileRead],
    summary="ファイル構成",
    description=(
        "取り込み時の列順・エンコーディング・改行を記録したもの。"
        "Export でこれを基準に元の形を復元する（設計書 E-4）。"
    ),
)
def list_files(dataset: RequireDatasetAccess, db: DbSession) -> list[DatasetFileRead]:
    return [
        DatasetFileRead.model_validate(item) for item in dataset_service.list_files(db, dataset.id)
    ]


@router.delete(
    "/{dataset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Dataset 削除",
)
def delete_dataset(
    dataset: RequireDatasetManageDatasets,
    auth: CurrentAuth,
    db: DbSession,
    version: int = Query(description="楽観的ロック用。取得時の version を送る"),
    delete_original: bool = Query(default=False, description="原本 ZIP も削除するか（要件40）"),
) -> Response:
    original_path = dataset.original_file_path

    dataset_service.delete_dataset(db, dataset_id=dataset.id, version=version, actor=auth.user)
    # トランザクションが確定してからファイルを消す（ロールバック時に孤児にしない）。
    db.commit()

    if delete_original and original_path:
        try:
            get_file_store().delete(original_path)
        except Exception:
            logger.warning(
                "failed to delete dataset original after commit",
                extra={"extra_fields": {"dataset_id": dataset.id}},
            )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{dataset_id}/copy",
    response_model=DatasetCopyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Dataset を複製（前回の改正をひな形にする）",
    description=(
        "**ダイヤ改正のたびに全部を打ち直させない**（設計書 E-11）。"
        "改正で変わるのは時刻と一部の便であり、事業者・停留所・路線はほとんど変わらない。\n\n"
        "`depth` は累積: `agency`（事業者情報だけ） / `network`（+ 停留所・路線） / "
        "`all`（+ 便・時刻）。任意の組み合わせを許さないのは、参照切れの Dataset を"
        "作れてしまうためである。\n\n"
        "**原本 ZIP と Validation の結果は引き継がない。** 複製の原本は"
        "「取り込んだファイル」ではなく、実行していない検査を「済み」に見せない。"
    ),
    responses={
        409: {"description": "DUPLICATE_DATASET_NAME / DATASET_BUSY"},
        422: {"description": "VALIDATION_ERROR（ID が空の行があるなど）"},
    },
)
def copy_dataset(
    payload: DatasetCopyRequest,
    dataset: RequireDatasetManageDatasets,
    auth: CurrentAuth,
    db: DbSession,
    response: Response,
) -> DatasetCopyResponse:
    target, counts = dataset_copy_service.copy_dataset(
        db,
        source=dataset,
        name=payload.name,
        description=payload.description,
        depth=payload.depth,
        actor=auth.user,
    )

    notes = [
        "原本 ZIP は引き継いでいません（複製は取り込んだファイルを持ちません）。",
        "Validation は実行していません。複製後に実行してください。",
    ]
    if dataset.has_passthrough_extensions:
        # **黙って落とさない。** 原本 ZIP にしか無いファイル（Tier D）は
        # 複製に含められない（設計書 D-15）
        notes.append(
            "元の Dataset は検査・編集の対象外のファイル（Flex 等）を含みます。"
            "それらは複製に含まれていません。"
        )
    if payload.depth != "all":
        notes.append(f"{dataset_copy_service.DEPTH_LABELS[payload.depth]}までを複製しました。")

    response.headers["Location"] = f"/api/datasets/{target.id}"
    return DatasetCopyResponse(
        dataset=_read_with_permissions(db, target, user=auth.user),
        source_dataset_id=dataset.id,
        depth=payload.depth,
        copied_rows=counts,
        notes=notes,
    )


# -----------------------------------------------------------------------------
# Export（API 設計 5-3 / 設計書 G-3）
# -----------------------------------------------------------------------------
@router.post(
    "/{dataset_id}/exports",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="GTFS を ZIP へ出力",
    description=(
        "**編集した内容を書き戻す**（要件28 / 設計書 G-3）。列順は原本に合わせ、"
        "未知列は元の位置へ戻し、解決できなかった参照は退避した原本の値を書く。\n\n"
        "`target_spec`: `gtfs_jp_4`（既定。旧版 JP 拡張を出さない） / `gtfs_jp_3`"
        "（旧版拡張も出す） / `international`（GTFS Schedule） / "
        "`as_imported`（取り込み時の構成のまま）。\n\n"
        "**ERROR があっても出力する。** 「壊れているが手元で直したい」を塞がない"
        "ためで、件数は成果物の `error_count` に残る。`export.block_on_error` を"
        "有効にした環境では 409 になり、admin だけが `ignore_errors` で解除できる。 "
        "成果物の `compliance_status` は、検証済みで ERROR 0 かつ未検証ファイルなしなら "
        "`compliant`、ERROR があれば `errors`、検証省略や Tier D ファイル同梱なら "
        "`unverified`、`as_imported` なら `not_applicable` を返す。 "
        "**202 を返し、Job で書き出す。** 10 万行なら 3 秒で終わるが、100 万行級では"
        "HTTP の待ち時間に収まらない。完了後 `jobs.result.export_id` から成果物を引く。"
    ),
    responses={
        409: {"description": "DATASET_BUSY / PASSTHROUGH_UNAVAILABLE"},
        422: {"description": "VALIDATION_ERROR（target_spec が不正）"},
    },
)
def create_export(
    payload: ExportRequest,
    dataset: RequireDatasetExport,
    auth: CurrentAuth,
    db: DbSession,
    response: Response,
) -> JobRead:
    # **ignore_errors は admin だけ**（API 設計 5-3）。ERROR での出力を
    # 禁止した環境で、editor が自分で解除できてはその設定に意味が無い
    if payload.ignore_errors and auth.user.role != "admin":
        raise ForbiddenError(
            "ignore_errors は管理者のみ指定できます。この環境は ERROR での出力を禁止する設定です。"
        )

    # 出力を始める前に判定する（Job を無駄に走らせない / API 設計 5-3）
    export_service.resolve_target_spec(dataset, payload.target_spec)
    export_service.check_passthrough_available(db, dataset)

    job = job_service.create(
        db,
        job_type="EXPORT",
        dataset_id=dataset.id,
        project_id=dataset.project_id,
        params={
            "target_spec": payload.target_spec,
            "skip_validation": payload.skip_validation,
            "ignore_errors": payload.ignore_errors,
        },
        actor=auth.user,
    )
    db.commit()

    job_service.enqueue_job(db, job, export_gtfs_zip)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobRead.model_validate(job)


@router.get(
    "/{dataset_id}/exports",
    response_model=list[ExportRead],
    summary="Export の履歴",
    description=(
        "**何を・いつ・どの版で出したかを残す。** 提出物との突き合わせに使う。"
        "`compliance_status` と `compliant` で準拠判定を確認できる。"
    ),
)
def list_exports(dataset: RequireDatasetAccess, db: DbSession) -> list[ExportRead]:
    return [ExportRead.model_validate(item) for item in export_service.list_exports(db, dataset.id)]


@router.get(
    "/{dataset_id}/exports/{export_id}",
    response_model=ExportRead,
    summary="Export の詳細",
    description=(
        "**汎用テーブルより先に置く。** この経路が無いと "
        "`/{ds}/{resource}/{pk}` に落ちて「テーブルが見つかりません: exports」"
        "という無関係な 404 になる（実際にそうなっていた）。"
    ),
)
def get_export(dataset: RequireDatasetAccess, export_id: int, db: DbSession) -> ExportRead:
    return ExportRead.model_validate(export_service.get_export(db, dataset.id, export_id))


@router.get(
    "/{dataset_id}/exports/{export_id}/download",
    summary="出力した ZIP のダウンロード",
    description=(
        "`Content-Disposition` と `X-Checksum-SHA256` を付けて返す。"
        "成果物が消えていれば 404（履歴の行は残る）。"
    ),
    responses={200: {"content": {"application/zip": {}}}, 404: {"description": "NOT_FOUND"}},
)
def download_export(dataset: RequireDatasetAccess, export_id: int, db: DbSession) -> FileResponse:
    export, path = export_service.open_export_file(db, dataset.id, export_id)

    return FileResponse(
        path,
        media_type="application/zip",
        filename=export.filename,
        headers={"X-Checksum-SHA256": export.sha256 or ""},
    )


@router.delete(
    "/{dataset_id}/exports/{export_id}",
    response_model=ExportRead,
    summary="出力した ZIP の削除",
    description="**履歴の行は残す**（何を出したかの記録に価値がある）。ファイルだけ消す。",
)
def delete_export(
    dataset: RequireDatasetExport, export_id: int, auth: CurrentAuth, db: DbSession
) -> ExportRead:
    existing = export_service.get_export(db, dataset.id, export_id)
    file_path = existing.file_path
    export = export_service.delete_export(db, dataset.id, export_id, actor=auth.user)
    # トランザクションが確定してから物理ファイルを消す。
    db.commit()
    if file_path:
        try:
            get_file_store().delete(file_path)
        except Exception:
            logger.warning(
                "failed to delete export file after commit",
                extra={"extra_fields": {"dataset_id": dataset.id, "export_id": export_id}},
            )
    return ExportRead.model_validate(export)
