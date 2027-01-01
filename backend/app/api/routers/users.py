"""ユーザー管理エンドポイント（admin 専用）。API 設計 3-2。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response, status

from app.api.deps import DbSession, RequireManageUsers
from app.api.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    PageParam,
    PageResponse,
    PageSizeParam,
    to_page_response,
)
from app.api.schemas.user import (
    PasswordReset,
    RevokedSessions,
    Role,
    SessionRead,
    UserCreate,
    UserRead,
    UserUpdate,
    user_read,
)
from app.repositories import project_member_repository
from app.services import user_service

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=PageResponse[UserRead], summary="ユーザー一覧")
def list_users(
    auth: RequireManageUsers,
    db: DbSession,
    page: PageParam = 1,
    page_size: PageSizeParam = DEFAULT_PAGE_SIZE,
    role: Role | None = None,
    is_active: bool | None = None,
    q: str | None = Query(default=None, description="username / email の部分一致"),
) -> PageResponse[UserRead]:
    result = user_service.list_users(
        db,
        page=page,
        page_size=page_size,
        role=role,
        is_active=is_active,
        keyword=q,
    )
    # **表示専用の補足情報。** role(グローバル)が "viewer" でも、自分の
    # Project では owner ということがある（オンラインサインアップの既定）。
    # 権限判定には使わない、一覧での見え方を補うだけの値（設計書 E-11）。
    owner_ids = project_member_repository.bulk_owner_user_ids(
        db, [item.id for item in result.items]
    )
    response = to_page_response(result, UserRead)
    for read, user in zip(response.items, result.items, strict=True):
        read.is_project_owner = user.id in owner_ids
        read.routing_api_key_configured = user.routing_api_key_encrypted is not None
    return response


@router.post(
    "",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="ユーザー作成",
    responses={409: {"description": "DUPLICATE_USERNAME / DUPLICATE_EMAIL"}},
)
def create_user(
    payload: UserCreate, auth: RequireManageUsers, db: DbSession, response: Response
) -> UserRead:
    user = user_service.create_user(
        db,
        username=payload.username,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        actor=auth.user,
    )
    response.headers["Location"] = f"/api/users/{user.id}"
    return user_read(user)


@router.get("/{user_id}", response_model=UserRead, summary="ユーザー取得")
def get_user(user_id: int, auth: RequireManageUsers, db: DbSession) -> UserRead:
    return user_read(user_service.get_user(db, user_id))


@router.patch(
    "/{user_id}",
    response_model=UserRead,
    summary="ユーザー更新",
    responses={
        403: {"description": "FORBIDDEN（最後の admin / 自分自身の変更）"},
        409: {"description": "VERSION_CONFLICT / DUPLICATE_EMAIL"},
        422: {"description": "VALIDATION_ERROR（role=admin なのに is_system_admin=false 等）"},
    },
)
def update_user(
    user_id: int, payload: UserUpdate, auth: RequireManageUsers, db: DbSession
) -> UserRead:
    user = user_service.update_user(
        db,
        user_id=user_id,
        version=payload.version,
        actor=auth.user,
        email=payload.email,
        role=payload.role,
        is_active=payload.is_active,
        is_system_admin=payload.is_system_admin,
    )
    return user_read(user)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="ユーザーを無効化",
    description=(
        "物理削除はしない。`is_active = false` にして全セッションを失効させる。"
        "操作履歴の参照を保つため（設計書 E-7）。冪等。"
    ),
)
def deactivate_user(user_id: int, auth: RequireManageUsers, db: DbSession) -> Response:
    user_service.deactivate_user(db, user_id=user_id, actor=auth.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{user_id}/password",
    response_model=RevokedSessions,
    summary="パスワードをリセット",
)
def reset_password(
    user_id: int, payload: PasswordReset, auth: RequireManageUsers, db: DbSession
) -> RevokedSessions:
    revoked = user_service.reset_password(
        db, user_id=user_id, new_password=payload.new_password, actor=auth.user
    )
    return RevokedSessions(revoked=revoked)


@router.get(
    "/{user_id}/sessions",
    response_model=list[SessionRead],
    summary="有効なセッション一覧",
)
def list_sessions(user_id: int, auth: RequireManageUsers, db: DbSession) -> list[SessionRead]:
    sessions = user_service.list_sessions(db, user_id=user_id)
    return [SessionRead.model_validate(item) for item in sessions]


@router.delete(
    "/{user_id}/sessions",
    response_model=RevokedSessions,
    summary="全セッションを失効",
)
def revoke_sessions(user_id: int, auth: RequireManageUsers, db: DbSession) -> RevokedSessions:
    revoked = user_service.revoke_sessions(db, user_id=user_id, actor=auth.user)
    return RevokedSessions(revoked=revoked)
