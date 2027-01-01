"""Project 管理。API 設計 4章。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.logging import get_logger
from app.models.project import PROJECT_PLANS, Project, ProjectAgencyProfile
from app.models.user import User
from app.repositories import project_repository
from app.repositories.pagination import Page
from app.services import audit_service
from app.services.optimistic_lock import check_version

logger = get_logger(__name__)


def get_project(session: Session, project_id: int, *, for_update: bool = False) -> Project:
    if for_update:
        project = session.execute(
            select(Project).where(Project.id == project_id).with_for_update()
        ).scalar_one_or_none()
    else:
        project = project_repository.get_by_id(session, project_id)
    if project is None:
        raise NotFoundError("Project が見つかりません。")
    return project


def list_projects(
    session: Session,
    *,
    user: User,
    page: int,
    page_size: int,
    keyword: str | None = None,
    sort: str = "name",
) -> Page[Project]:
    # ソート列はホワイトリストと照合する（API 設計 1-6）。
    # 文字列をそのまま ORDER BY へ渡す実装は SQL Injection の入口になる。
    if sort.lstrip("-") not in project_repository.SORTABLE_COLUMNS:
        allowed = ", ".join(sorted(project_repository.SORTABLE_COLUMNS))
        raise ValidationError(
            f"sort に指定できるのは {allowed} です。",
            code="INVALID_SORT_FIELD",
            http_status=400,
            details=[{"field": "sort", "code": "NOT_SORTABLE", "message": f"不正な列: {sort}"}],
        )

    return project_repository.list_projects(
        session, user=user, page=page, page_size=page_size, keyword=keyword, sort=sort
    )


def create_project(session: Session, *, name: str, description: str | None, actor: User) -> Project:
    _ensure_name_available(session, name)

    project = project_repository.add(
        session,
        Project(
            name=name,
            description=description,
            created_by=actor.id,
            updated_by=actor.id,
        ),
    )

    # 作成者を owner として追加する。システム管理者もメンバーでなければ
    # データ本体へアクセスできないため、作成直後に自分で使える状態にする。
    from app.services import project_member_service

    project_member_service.add_member(session, project, user_id=actor.id, role="owner", actor=actor)

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        project_id=project.id,
        entity_type="projects",
        entity_id=project.id,
        summary=f"Project「{project.name}」を作成",
        after=_audit_snapshot(project),
    )
    logger.info(
        "project created",
        extra={"extra_fields": {"project_id": project.id, "actor_id": actor.id}},
    )
    return project


def update_project(
    session: Session,
    *,
    project_id: int,
    version: int,
    actor: User,
    name: str | None = None,
    description: str | None = None,
    plan: str | None = None,
) -> Project:
    project = get_project(session, project_id, for_update=True)
    check_version(
        entity=project,
        expected_version=version,
        entity_name="Project",
        current=_snapshot(project),
    )

    before_snapshot = _audit_snapshot(project)
    if name is not None and name.lower() != project.name.lower():
        _ensure_name_available(session, name, exclude_project_id=project.id)
        project.name = name

    if description is not None:
        project.description = description

    if plan is not None:
        if plan not in PROJECT_PLANS:
            raise ValidationError(
                f"plan は {', '.join(PROJECT_PLANS)} のいずれかです。",
                details=[
                    {"field": "plan", "code": "INVALID_VALUE", "message": f"不正な値: {plan}"}
                ],
            )
        project.plan = plan

    project.updated_by = actor.id
    session.flush()

    before, after = audit_service.changed_fields(before_snapshot, _audit_snapshot(project))
    if after:
        audit_service.record(
            session,
            action="UPDATE",
            actor=actor,
            project_id=project.id,
            entity_type="projects",
            entity_id=project.id,
            summary=f"Project「{project.name}」の設定を変更",
            before=before,
            after=after,
        )
    logger.info(
        "project updated",
        extra={"extra_fields": {"project_id": project.id, "actor_id": actor.id}},
    )
    return project


def delete_project(session: Session, *, project_id: int, version: int, actor: User) -> None:
    """Project を削除する。配下に Dataset があれば拒否する。

    Project 削除で Dataset を巻き込まない（設計書 E-3 の ON DELETE RESTRICT）。
    「黙って関連データを削除しない」（要件16）を Project にも適用する。
    """
    project = get_project(session, project_id, for_update=True)
    check_version(
        entity=project,
        expected_version=version,
        entity_name="Project",
        current=_snapshot(project),
    )

    dataset_count = project_repository.count_datasets(session, project_id)
    if dataset_count > 0:
        raise ConflictError(
            f"この Project には Dataset が {dataset_count} 件あります。"
            "先に Project 内の Dataset をすべて削除してください。",
            code="REFERENCED",
            details={
                "deletable": False,
                "references": [
                    {"table": "datasets", "count": dataset_count, "cascade_allowed": False}
                ],
            },
        )

    # 削除後も残る（project_id は SET NULL。対象は entity_id と summary で追える）
    audit_service.record(
        session,
        action="DELETE",
        actor=actor,
        project_id=project.id,
        entity_type="projects",
        entity_id=project.id,
        summary=f"Project「{project.name}」を削除",
        before=_audit_snapshot(project),
    )
    project_repository.delete(session, project)

    logger.info(
        "project deleted",
        extra={
            "extra_fields": {
                "project_id": project_id,
                "name": project.name,
                "actor_id": actor.id,
            }
        },
    )


# -----------------------------------------------------------------------------
def _ensure_name_available(
    session: Session, name: str, *, exclude_project_id: int | None = None
) -> None:
    existing = project_repository.get_by_name(session, name)
    if existing is not None and existing.id != exclude_project_id:
        raise ConflictError(
            "同じ名前の Project が既にあります。",
            code="DUPLICATE_PROJECT_NAME",
            details={"field": "name", "conflicting_project_id": existing.id},
        )


def _audit_snapshot(project: Project) -> dict[str, object]:
    return {
        "name": project.name,
        "description": project.description,
        "plan": project.plan,
    }


def _snapshot(project: Project) -> dict[str, object]:
    """409 の `details.current` に載せる現在値。"""
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "plan": project.plan,
        "version": project.version,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
    }


# -----------------------------------------------------------------------------
# 事業者情報（設計書 E-10）
# -----------------------------------------------------------------------------
# **入力の種であって、フィードの真実ではない。** ここを直しても既存の Dataset の
# 行は変わらない（変わったら公開済みのフィードが黙って書き換わる）。使われるのは
# 「+ 新規」の初期値としてだけである（`new_row_defaults`）。
PROFILE_FIELDS = (
    "agency_id",
    "agency_name",
    "agency_url",
    "agency_phone",
    "agency_email",
    "agency_fare_url",
    "publisher_name",
    "publisher_url",
    "official_name",
    "zip_number",
    "address",
    "president_pos",
    "president_name",
)


def get_agency_profile(session: Session, project_id: int) -> ProjectAgencyProfile | None:
    """事業者情報。まだ保存されていなければ None。"""
    get_project(session, project_id)
    return session.get(ProjectAgencyProfile, project_id)


def put_agency_profile(
    session: Session,
    *,
    project_id: int,
    values: dict[str, str | None],
    version: int | None,
    actor: User,
) -> ProjectAgencyProfile:
    """作成兼更新。

    **1:0..1 なので `POST` と `PUT` を分けない。** 親（Project）が決まっており
    ID を採番する余地がないため、利用者に「作成」と「更新」を選ばせる意味がない
    （旧版 JP 拡張で同じ判断をしている / API 設計 6-9）。

    `version` は既にある場合だけ必須。無い場合に要求すると、初回保存のために
    「まだ無いものの version」を送らせることになる。
    """
    project = get_project(session, project_id)
    profile = session.get(ProjectAgencyProfile, project_id)

    if profile is None:
        profile = ProjectAgencyProfile(project_id=project_id, created_by=actor.id)
        session.add(profile)
    else:
        if version is None:
            raise ValidationError("version を指定してください。", details={"field": "version"})
        check_version(
            entity=profile,
            expected_version=version,
            entity_name="事業者情報",
            current=_profile_snapshot(profile),
        )

    before = _profile_snapshot(profile) if profile.version else None
    for field in PROFILE_FIELDS:
        # 空文字は「未設定」として扱う。空白だけの値を残さない
        raw = values.get(field)
        cleaned = raw.strip() if isinstance(raw, str) else raw
        setattr(profile, field, cleaned or None)

    profile.updated_by = actor.id
    session.flush()

    audit_service.record(
        session,
        action="UPDATE" if before else "CREATE",
        actor=actor,
        project_id=project.id,
        entity_type="project_agency_profiles",
        entity_id=profile.project_id,
        summary=f"事業者情報: {profile.agency_name or '(名称なし)'}",
        before=before,
        after=_profile_snapshot(profile),
    )
    return profile


def _profile_snapshot(profile: ProjectAgencyProfile) -> dict[str, object]:
    return {field: getattr(profile, field) for field in PROFILE_FIELDS}
