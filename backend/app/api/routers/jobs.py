"""Background Job エンドポイント（要件37 / API 設計 8章）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import Select, or_, select

from app.api.deps import CurrentAuth, DbSession
from app.api.schemas.dataset import JobRead
from app.api.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.errors import ForbiddenError, NotFoundError
from app.models.operations import Job
from app.models.project_member import ProjectMember
from app.models.user import User
from app.repositories.pagination import paginate
from app.security import project_scope
from app.security.permissions import Permission
from app.services import job_service

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _ensure_job_access(db: DbSession, job: Job, *, user: User) -> None:
    """Job の所属 Project を確認する（閲覧用）。

    `project_id` の無い Job（実データでは今のところ無いが、将来のシステム
    全体のジョブに備える）はシステム管理者だけに見せる。
    """
    if job.project_id is None:
        if not user.is_system_admin:
            raise NotFoundError("Job が見つかりません。")
        return
    if not project_scope.can_access_project_data(db, user=user, project_id=job.project_id):
        raise NotFoundError("Job が見つかりません。")


def _ensure_job_permission(db: DbSession, job: Job, *, user: User, permission: Permission) -> None:
    """`_ensure_job_access` に加え、指定した権限も要求する（操作用）。"""
    _ensure_job_access(db, job, user=user)
    if job.project_id is None:
        return  # is_system_admin であることは _ensure_job_access で確認済み
    if not project_scope.has_project_permission(
        db, user=user, project_id=job.project_id, permission=permission
    ):
        raise ForbiddenError(
            "この操作を行う権限がありません。", details={"required_permission": permission.value}
        )


@router.get("", response_model=PageResponse[JobRead], summary="Job 一覧")
def list_jobs(
    auth: CurrentAuth,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
    dataset_id: int | None = None,
    job_type: str | None = Query(default=None, alias="type"),
    status_filter: str | None = Query(default=None, alias="status"),
) -> PageResponse[JobRead]:
    statement: Select[tuple[Job]] = select(Job)

    # **複数事業者対応。** システム管理者も含めて、所属する Project の Job だけに
    # 絞る（SQL の段階で絞り、行ごとの Python チェックにしない）。Project に
    # 属さないシステム全体の Job はシステム管理者だけに返す。
    member_projects = select(ProjectMember.project_id).where(ProjectMember.user_id == auth.user.id)
    if auth.user.is_system_admin:
        statement = statement.where(
            or_(Job.project_id.is_(None), Job.project_id.in_(member_projects))
        )
    else:
        statement = statement.where(Job.project_id.in_(member_projects))

    if dataset_id is not None:
        statement = statement.where(Job.dataset_id == dataset_id)
    if job_type is not None:
        statement = statement.where(Job.type == job_type)
    if status_filter is not None:
        statement = statement.where(Job.status == status_filter)

    statement = statement.order_by(Job.queued_at.desc())
    result = paginate(db, statement, page=page, page_size=page_size, count=True)
    return to_page_response(result, JobRead)


@router.get(
    "/{job_id}",
    response_model=JobRead,
    summary="Job の状態",
    description="ポーリング間隔は Retry-After ヘッダで示す（既定 2 秒）。",
)
def get_job(job_id: int, auth: CurrentAuth, db: DbSession, response: Response) -> JobRead:
    job = job_service.get(db, job_id)
    _ensure_job_access(db, job, user=auth.user)

    # 実行中のみポーリングを促す。完了後に無駄なリクエストをさせない。
    if job.status in ("queued", "running"):
        response.headers["Retry-After"] = "2"

    return JobRead.model_validate(job)


@router.post(
    "/{job_id}/cancel",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Job のキャンセルを要求",
    description=(
        "協調的キャンセル。queued なら即座に canceled、running なら"
        "フラグを立てて Worker が次のチェックポイントで停止する。"
    ),
    responses={409: {"description": "既に終了している"}},
)
def cancel_job(job_id: int, auth: CurrentAuth, db: DbSession) -> JobRead:
    from app.errors import ConflictError

    job = job_service.get(db, job_id)
    _ensure_job_permission(db, job, user=auth.user, permission=Permission.EDIT_GTFS)
    if not job_service.request_cancel(db, job):
        raise ConflictError(
            f"この Job は既に {job.status} のためキャンセルできません。",
            details={"status": job.status},
        )
    db.commit()
    job_service.discard_canceled_upload(job)
    return JobRead.model_validate(job)
