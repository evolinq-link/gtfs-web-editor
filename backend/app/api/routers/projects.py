"""Project エンドポイント。API 設計 4章。

閲覧は viewer 以上（認証済みなら誰でも）、作成・更新・削除は admin のみ。
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentAuth,
    DbSession,
    RequireManageProjects,
    RequireProjectAccess,
    RequireProjectViewAudit,
)
from app.api.schemas.audit_log import AuditLogRead
from app.api.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.api.schemas.project import (
    AgencyProfileRead,
    AgencyProfileWrite,
    PlanFeatureFlags,
    ProjectCreate,
    ProjectPermissionFlags,
    ProjectRead,
    ProjectUpdate,
)
from app.errors import ForbiddenError
from app.models.project import Project
from app.models.user import User
from app.security import plan_features as plan_features_module
from app.security import project_scope
from app.security.permissions import Permission, has_permission
from app.services import audit_service, project_service

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _require_project_edit_or_manage(db: Session, project: Project, *, user: User) -> None:
    """Project の設定変更は、Project の編集権限またはシステム管理者の
    Project 管理権限で許可する（データ本体へのアクセスとは分ける）。"""
    if project_scope.has_project_permission(
        db, user=user, project_id=project.id, permission=Permission.EDIT_GTFS
    ):
        return
    if user.is_system_admin and has_permission(user.role, Permission.MANAGE_PROJECTS):
        return
    raise ForbiddenError(
        "この操作を行う権限がありません。",
        details={"required_permission": Permission.EDIT_GTFS.value},
    )


def _require_project_edit_or_manage_dep(
    project: RequireProjectAccess, auth: CurrentAuth, db: DbSession
) -> Project:
    _require_project_edit_or_manage(db, project, user=auth.user)
    return project


RequireProjectEditOrManage = Annotated[Project, Depends(_require_project_edit_or_manage_dep)]


def _read_with_permissions(db: Session, project: Project, *, user: User) -> ProjectRead:
    read = ProjectRead.model_validate(project)
    read.permissions = ProjectPermissionFlags(
        **project_scope.project_permission_flags(db, user=user, project_id=project.id)
    )
    # プラン(free/basic)の判定は project.plan を見るだけの純粋な計算で、
    # 追加の SELECT を発生させない(一覧でも N+1 にならない)。
    read.plan_features = PlanFeatureFlags(
        **plan_features_module.plan_feature_flags(project, user=user)
    )
    return read


@router.get("", response_model=PageResponse[ProjectRead], summary="Project 一覧")
def list_projects(
    auth: CurrentAuth,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
    q: str | None = Query(default=None, description="name / description の部分一致"),
    sort: str = Query(default="name", description="name / created_at / updated_at。- で降順"),
) -> PageResponse[ProjectRead]:
    result = project_service.list_projects(
        db, user=auth.user, page=page, page_size=page_size, keyword=q, sort=sort
    )
    # 行ごとに実効権限を問い合わせず(N+1)、1 回の IN 句でまとめて引く
    flags_by_id = project_scope.bulk_project_permission_flags(
        db, user=auth.user, project_ids=[item.id for item in result.items]
    )
    response = to_page_response(result, ProjectRead)
    for read, project in zip(response.items, result.items, strict=True):
        read.permissions = ProjectPermissionFlags(**flags_by_id[project.id])
        # プランは project.plan を見るだけなので、一覧でも DB 往復は増えない
        read.plan_features = PlanFeatureFlags(
            **plan_features_module.plan_feature_flags(project, user=auth.user)
        )
    return response


@router.post(
    "",
    response_model=ProjectRead,
    status_code=status.HTTP_201_CREATED,
    summary="Project 作成",
    responses={409: {"description": "DUPLICATE_PROJECT_NAME"}},
)
def create_project(
    payload: ProjectCreate,
    auth: RequireManageProjects,
    db: DbSession,
    response: Response,
) -> ProjectRead:
    project = project_service.create_project(
        db, name=payload.name, description=payload.description, actor=auth.user
    )
    response.headers["Location"] = f"/api/projects/{project.id}"
    return _read_with_permissions(db, project, user=auth.user)


@router.get("/{project_id}", response_model=ProjectRead, summary="Project 取得")
def get_project(project: RequireProjectAccess, auth: CurrentAuth, db: DbSession) -> ProjectRead:
    return _read_with_permissions(db, project, user=auth.user)


@router.patch(
    "/{project_id}",
    response_model=ProjectRead,
    summary="Project 更新",
    description=(
        "名前・説明の変更はそのProjectの edit_gtfs 権限（editor以上）で行える。"
        "プラン(plan)の変更だけは manage_projects（システム管理者）が必要。"
    ),
    responses={
        403: {"description": "FORBIDDEN（プラン変更には manage_projects 権限が必要）"},
        409: {"description": "VERSION_CONFLICT / DUPLICATE_PROJECT_NAME"},
    },
)
def update_project(
    project_id: int,
    payload: ProjectUpdate,
    project: RequireProjectEditOrManage,
    auth: CurrentAuth,
    db: DbSession,
) -> ProjectRead:
    # プランの変更（課金に関わる）だけは、そのProjectでの役割に関わらず
    # システム管理者権限を要求する。
    if payload.plan is not None and not has_permission(auth.user.role, Permission.MANAGE_PROJECTS):
        raise ForbiddenError(
            "プランの変更には管理者の権限が必要です。",
            details={"required_permission": Permission.MANAGE_PROJECTS.value},
        )

    updated = project_service.update_project(
        db,
        project_id=project_id,
        version=payload.version,
        actor=auth.user,
        name=payload.name,
        description=payload.description,
        plan=payload.plan,
    )
    return _read_with_permissions(db, updated, user=auth.user)


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Project 削除",
    description=(
        "配下に Dataset があれば 409 REFERENCED を返す。"
        "Project 削除で Dataset を巻き込まない（要件16）。"
    ),
    responses={409: {"description": "REFERENCED / VERSION_CONFLICT"}},
)
def delete_project(
    project_id: int,
    auth: RequireManageProjects,
    db: DbSession,
    version: int = Query(description="楽観的ロック用。取得時の version を送る"),
) -> Response:
    project_service.delete_project(db, project_id=project_id, version=version, actor=auth.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -----------------------------------------------------------------------------
# 事業者情報（API 設計 4-5 / 設計書 E-10）
# -----------------------------------------------------------------------------
@router.get(
    "/{project_id}/agency-profile",
    response_model=AgencyProfileRead,
    summary="事業者情報の取得",
    description=(
        "**新規行の初期値として使う値**（設計書 E-10）。フィードの真実ではない。"
        "まだ保存されていない場合も 200 で返し、`configured: false` を立てる"
        "（画面が「未設定」を描けるようにするため）。"
    ),
)
def get_agency_profile(project: RequireProjectAccess, db: DbSession) -> AgencyProfileRead:
    profile = project_service.get_agency_profile(db, project.id)
    if profile is None:
        return AgencyProfileRead(project_id=project.id, configured=False)
    return AgencyProfileRead.model_validate(profile)


@router.put(
    "/{project_id}/agency-profile",
    response_model=AgencyProfileRead,
    summary="事業者情報の保存（作成兼更新）",
    description=(
        "**既存の Dataset は変更しない。** ここに入れた値は以後の「+ 新規」の"
        "初期値として出るだけで、既にある行は書き換えない（種であって参照ではない）。"
        "権限は `edit_gtfs`（GTFS を入力する人が使う値であり、Project の作成・削除"
        "とは別の権限にしている）。"
    ),
    responses={409: {"description": "VERSION_CONFLICT"}, 422: {"description": "VALIDATION_ERROR"}},
)
def put_agency_profile(
    payload: AgencyProfileWrite,
    project: RequireProjectEditOrManage,
    auth: CurrentAuth,
    db: DbSession,
) -> AgencyProfileRead:
    profile = project_service.put_agency_profile(
        db,
        project_id=project.id,
        values=payload.model_dump(exclude={"version"}),
        version=payload.version,
        actor=auth.user,
    )
    return AgencyProfileRead.model_validate(profile)


# -----------------------------------------------------------------------------
# 監査ログ閲覧（要件26 / 設計書 E-7・E-11 / レビュー指摘⑥）
# -----------------------------------------------------------------------------
@router.get(
    "/{project_id}/audit-log",
    response_model=PageResponse[AuditLogRead],
    summary="監査ログ閲覧",
    description=(
        "`project_id` で絞り込む。任意の `dataset_id` クエリでさらに、特定の"
        "Dataset だけの操作履歴に絞れる（例:「stop_times.txt を誰が触ったか」）。"
    ),
)
def get_audit_log(
    project: RequireProjectViewAudit,
    db: DbSession,
    dataset_id: int | None = Query(default=None, description="この Dataset の履歴だけに絞る"),
    action: str | None = Query(default=None, description="操作種別で絞る（CREATE / UPDATE など）"),
    user_id: int | None = Query(default=None, description="操作した利用者で絞る"),
    date_from: date | None = Query(default=None, description="対象期間の開始日（JST）"),
    date_to: date | None = Query(default=None, description="対象期間の終了日（JST・その日を含む）"),
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
) -> PageResponse[AuditLogRead]:
    result = audit_service.list_audit_logs(
        db,
        project_id=project.id,
        dataset_id=dataset_id,
        action=action,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    items = []
    for log in result.items:
        item = AuditLogRead.model_validate(log)
        item.diff = audit_service.summarize_diff(log)
        items.append(item)
    return PageResponse[AuditLogRead](
        items=items,
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        has_more=result.has_more,
    )
