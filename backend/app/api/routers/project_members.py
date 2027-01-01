"""Project メンバー管理エンドポイント（複数事業者対応 / 設計書 E-11）。

誰がメンバーを追加・変更・削除できるかは v1 では「システム管理者限定」
から始める（計画セクション7: Project 内 owner への開放は未確定）。
`RequireManageProjects` は既存の Project 作成・削除と同じ、グローバルな
システム管理者専用の権限チェック。加えて `RequireProjectAccess` を通して
Project の取得自体も認可済みの経路（`app/api/deps.py`）に一本化する。
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import DbSession, RequireManageProjects, RequireProjectAccess
from app.api.schemas.project_member import (
    ProjectMemberCreate,
    ProjectMemberRead,
    ProjectMemberUpdate,
)
from app.services import project_member_service

router = APIRouter(prefix="/api/projects/{project_id}/members", tags=["project-members"])


@router.get("", response_model=list[ProjectMemberRead], summary="Project メンバー一覧")
def list_members(
    project: RequireProjectAccess, auth: RequireManageProjects, db: DbSession
) -> list[ProjectMemberRead]:
    members = project_member_service.list_members(db, project)
    return [ProjectMemberRead.model_validate(member) for member in members]


@router.post(
    "",
    response_model=ProjectMemberRead,
    status_code=status.HTTP_201_CREATED,
    summary="Project メンバー追加",
    responses={
        404: {"description": "ユーザーが見つからない"},
        409: {"description": "DUPLICATE_PROJECT_MEMBER"},
        422: {"description": "VALIDATION_ERROR（role が不正）"},
    },
)
def add_member(
    payload: ProjectMemberCreate,
    project: RequireProjectAccess,
    auth: RequireManageProjects,
    db: DbSession,
    response: Response,
) -> ProjectMemberRead:
    member = project_member_service.add_member(
        db, project, user_id=payload.user_id, role=payload.role, actor=auth.user
    )
    response.headers["Location"] = f"/api/projects/{project.id}/members/{member.id}"
    return ProjectMemberRead.model_validate(member)


@router.patch(
    "/{member_id}",
    response_model=ProjectMemberRead,
    summary="Project メンバーの役割変更",
    responses={
        404: {"description": "メンバーが見つからない"},
        409: {"description": "VERSION_CONFLICT"},
        422: {"description": "VALIDATION_ERROR（role が不正）"},
    },
)
def update_member(
    member_id: int,
    payload: ProjectMemberUpdate,
    project: RequireProjectAccess,
    auth: RequireManageProjects,
    db: DbSession,
) -> ProjectMemberRead:
    member = project_member_service.update_member_role(
        db,
        project,
        member_id=member_id,
        role=payload.role,
        version=payload.version,
        actor=auth.user,
    )
    return ProjectMemberRead.model_validate(member)


@router.delete(
    "/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Project メンバー削除",
    responses={404: {"description": "メンバーが見つからない"}},
)
def remove_member(
    member_id: int,
    project: RequireProjectAccess,
    auth: RequireManageProjects,
    db: DbSession,
) -> Response:
    project_member_service.remove_member(db, project, member_id=member_id, actor=auth.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
