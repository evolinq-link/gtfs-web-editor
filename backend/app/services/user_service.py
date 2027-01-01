"""ユーザー管理（admin 専用の操作）。API 設計 3-2。

`users` テーブルは `created_by` / `updated_by` を持たない（設計書 E-1）ため、
「誰がこのユーザーを作り、権限を変え、無効化したか」は `audit_logs` に残す
（受入条件 AC-19）。パスワードなどの秘密の値は記録しない。

ユーザーは Project に属さないので `project_id=None` で入る。一覧 API は
`GET /api/projects/{id}/audit-log` しか無いため、この行はどの Project 画面にも
表示されない（将来 Project に閉じない一覧 API を足すまでは DB を直接見る）。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.errors import ConflictError, NotFoundError, ValidationError
from app.logging import get_logger
from app.models.user import ROLES, User, UserSession
from app.repositories import session_repository, user_repository
from app.repositories.pagination import Page
from app.security.passwords import hash_password, validate_password_strength
from app.services import audit_service, mfa_service

logger = get_logger(__name__)


class LastAdminError(ConflictError):
    code = "FORBIDDEN"
    http_status = 403
    message = "最後の管理者を無効化・降格することはできません。"


def _now() -> datetime:
    return datetime.now(UTC)


def get_user(session: Session, user_id: int) -> User:
    user = user_repository.get_by_id(session, user_id)
    if user is None:
        raise NotFoundError("ユーザーが見つかりません。")
    return user


def list_users(
    session: Session,
    *,
    page: int,
    page_size: int,
    role: str | None = None,
    is_active: bool | None = None,
    keyword: str | None = None,
) -> Page[User]:
    if role is not None and role not in ROLES:
        raise ValidationError(
            f"role は {', '.join(ROLES)} のいずれかです。",
            details=[{"field": "role", "code": "INVALID_VALUE", "message": f"不正な値: {role}"}],
        )
    return user_repository.list_users(
        session,
        page=page,
        page_size=page_size,
        role=role,
        is_active=is_active,
        keyword=keyword,
    )


def create_user(
    session: Session,
    *,
    username: str,
    email: str,
    password: str,
    role: str,
    actor: User,
) -> User:
    _validate_role(role)
    validate_password_strength(password)
    ensure_unique(session, username=username, email=email)

    user = user_repository.add(
        session,
        User(
            username=username,
            email=email,
            password_hash=hash_password(password),
            role=role,
            is_active=True,
            # グローバル admin は「全事業者を横断できる」ことが意味の一部なので、
            # is_system_admin を独立して選ばせない（CHECK 制約
            # system_admin_role_consistency と同じ片方向の強制）。
            is_system_admin=(role == "admin"),
        ),
    )

    audit_service.record(
        session,
        action="CREATE",
        actor=actor,
        entity_type="users",
        entity_id=user.id,
        summary=f"ユーザー「{user.username}」を作成（権限: {user.role}）",
        after=_audit_snapshot(user),
    )
    logger.info(
        "user created",
        extra={"extra_fields": {"user_id": user.id, "role": role, "actor_id": actor.id}},
    )
    return user


def update_user(
    session: Session,
    *,
    user_id: int,
    version: int,
    actor: User,
    email: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
    is_system_admin: bool | None = None,
) -> User:
    user = get_user(session, user_id)
    _check_version(user, version)

    if role is not None:
        _validate_role(role)
        # 自分の Role 変更を禁じる。誤って権限を落として復旧できなくなるのを防ぐ。
        if user.id == actor.id and role != user.role:
            raise LastAdminError(
                "自分自身の権限は変更できません。他の管理者に依頼してください。",
                details={"reason": "self_role_change"},
            )
        if user.role == "admin" and role != "admin":
            _ensure_not_last_admin(session, user)

    if is_active is not None and not is_active:
        if user.id == actor.id:
            raise LastAdminError(
                "自分自身を無効化することはできません。",
                details={"reason": "self_deactivate"},
            )
        if user.role == "admin":
            _ensure_not_last_admin(session, user)

    before_snapshot = _audit_snapshot(user)
    before_system_admin = user.is_system_admin
    if is_system_admin is not None and is_system_admin != before_system_admin:
        # 自分自身の変更は禁じる（role と同じ理由: 誤って自分の横断アクセスを
        # 落として復旧できなくなるのを防ぐ）。
        if user.id == actor.id:
            raise LastAdminError(
                "自分自身のシステム管理者フラグは変更できません。他の管理者に依頼してください。",
                details={"reason": "self_system_admin_change"},
            )
        # CHECK 制約 system_admin_role_consistency と同じ片方向の強制を
        # アプリ側でも検証する。ここで弾かないと DB 制約違反が 500 になる。
        effective_role = role if role is not None else user.role
        if effective_role == "admin" and not is_system_admin:
            raise ValidationError(
                "role が admin のユーザーは is_system_admin を false にできません。",
                details=[
                    {
                        "field": "is_system_admin",
                        "code": "SYSTEM_ADMIN_REQUIRED_FOR_ADMIN_ROLE",
                        "message": "先に role を admin 以外へ変更してください。",
                    }
                ],
            )

    if email is not None and email.lower() != user.email.lower():
        ensure_unique(session, email=email, exclude_user_id=user.id)
        user.email = email

    if role is not None:
        user.role = role
        if role == "admin":
            # 降格時（admin → 他）は is_system_admin を落とさない。
            # 「全事業者を閲覧できる査察担当」のような、admin より弱いが
            # is_system_admin=true の状態は正当なので、片方向の強制のままにする。
            user.is_system_admin = True

    if is_system_admin is not None:
        user.is_system_admin = is_system_admin

    if is_active is not None:
        user.is_active = is_active
        if not is_active:
            # 無効化した瞬間にセッションと MFA の端末信頼を失効する。
            revoked = session_repository.revoke_all_for_user(session, user.id, _now())
            mfa_service.revoke_all_trusted_devices(session, user_id=user.id)
            logger.info(
                "user deactivated",
                extra={
                    "extra_fields": {
                        "user_id": user.id,
                        "revoked_sessions": revoked,
                        "actor_id": actor.id,
                    }
                },
            )

    session.flush()

    before, after = audit_service.changed_fields(before_snapshot, _audit_snapshot(user))
    if after:
        labels = "、".join(_AUDIT_LABELS[field] for field in after)
        audit_service.record(
            session,
            action="UPDATE",
            actor=actor,
            entity_type="users",
            entity_id=user.id,
            summary=f"ユーザー「{user.username}」の{labels}を変更",
            before=before,
            after=after,
        )

    logger.info("user updated", extra={"extra_fields": {"user_id": user.id, "actor_id": actor.id}})
    return user


def deactivate_user(session: Session, *, user_id: int, actor: User) -> User:
    """`DELETE /api/users/{id}` の実体。

    物理削除しない。`audit_logs.user_id` の参照を保ち「誰が操作したか」を
    失わないため（設計書 E-7）。冪等に振る舞う。
    """
    user = get_user(session, user_id)

    if not user.is_active:
        return user

    if user.id == actor.id:
        raise LastAdminError(
            "自分自身を無効化することはできません。", details={"reason": "self_deactivate"}
        )
    if user.role == "admin":
        _ensure_not_last_admin(session, user)

    user.is_active = False
    revoked = session_repository.revoke_all_for_user(session, user.id, _now())
    mfa_service.revoke_all_trusted_devices(session, user_id=user.id)
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        entity_type="users",
        entity_id=user.id,
        summary=f"ユーザー「{user.username}」を無効化",
        before={"is_active": True},
        after={"is_active": False},
    )

    logger.info(
        "user deactivated",
        extra={
            "extra_fields": {
                "user_id": user.id,
                "revoked_sessions": revoked,
                "actor_id": actor.id,
            }
        },
    )
    return user


def reset_password(session: Session, *, user_id: int, new_password: str, actor: User) -> int:
    """管理者によるパスワードリセット。対象の全セッションを失効させる。"""
    user = get_user(session, user_id)
    validate_password_strength(new_password)

    user.password_hash = hash_password(new_password)
    user.failed_login_count = 0
    user.locked_until = None
    revoked = session_repository.revoke_all_for_user(session, user.id, _now())
    mfa_service.revoke_all_trusted_devices(session, user_id=user.id)
    session.flush()

    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        entity_type="users",
        entity_id=user.id,
        summary=f"管理者がユーザー「{user.username}」のパスワードを再設定",
        after={"revoked_sessions": revoked},
    )
    logger.info(
        "password reset by admin",
        extra={
            "extra_fields": {
                "user_id": user.id,
                "actor_id": actor.id,
                "revoked_sessions": revoked,
            }
        },
    )
    return revoked


def list_sessions(session: Session, *, user_id: int) -> list[UserSession]:
    get_user(session, user_id)
    return session_repository.list_for_user(session, user_id)


def revoke_sessions(session: Session, *, user_id: int, actor: User) -> int:
    user = get_user(session, user_id)
    revoked = session_repository.revoke_all_for_user(session, user_id, _now())
    mfa_service.revoke_all_trusted_devices(session, user_id=user_id)
    audit_service.record(
        session,
        action="UPDATE",
        actor=actor,
        entity_type="users",
        entity_id=user.id,
        summary=f"ユーザー「{user.username}」を強制ログアウト",
        after={"revoked_sessions": revoked},
    )
    logger.info(
        "sessions revoked",
        extra={"extra_fields": {"user_id": user_id, "count": revoked, "actor_id": actor.id}},
    )
    return revoked


# -----------------------------------------------------------------------------
_AUDIT_LABELS = {
    "email": "メールアドレス",
    "role": "権限",
    "is_active": "有効状態",
    "is_system_admin": "システム管理者フラグ",
}


def _audit_snapshot(user: User) -> dict[str, object]:
    """監査ログに載せる項目。**パスワードなどの秘密の値は含めない。**"""
    return {field: getattr(user, field) for field in _AUDIT_LABELS}


def _validate_role(role: str) -> None:
    if role not in ROLES:
        raise ValidationError(
            f"role は {', '.join(ROLES)} のいずれかです。",
            details=[{"field": "role", "code": "INVALID_VALUE", "message": f"不正な値: {role}"}],
        )


def ensure_unique(
    session: Session,
    *,
    username: str | None = None,
    email: str | None = None,
    exclude_user_id: int | None = None,
) -> None:
    """一意性を事前に確認して 409 を返す。

    DB の UNIQUE 制約に任せると IntegrityError になり、どの列が衝突したのかを
    利用者へ伝えられない。制約は最後の砦として残す。

    公開関数にしているのは `signup_service.confirm_signup` からも呼ぶため
    （オンラインサインアップの完了時にも同じ重複チェック・エラーコードを使う）。
    """
    if username is not None:
        existing = user_repository.get_by_username(session, username)
        if existing is not None and existing.id != exclude_user_id:
            raise ConflictError(
                "このユーザー名は既に使われています。",
                code="DUPLICATE_USERNAME",
                details={"field": "username", "conflicting_user_id": existing.id},
            )

    if email is not None:
        existing = user_repository.get_by_email(session, email)
        if existing is not None and existing.id != exclude_user_id:
            raise ConflictError(
                "このメールアドレスは既に使われています。",
                code="DUPLICATE_EMAIL",
                details={"field": "email", "conflicting_user_id": existing.id},
            )


def _ensure_not_last_admin(session: Session, user: User) -> None:
    remaining = user_repository.count_active_admins(session, exclude_user_id=user.id)
    if remaining == 0:
        raise LastAdminError(details={"reason": "last_admin"})


def _check_version(user: User, version: int) -> None:
    from app.services.optimistic_lock import check_version

    check_version(entity=user, expected_version=version, entity_name="ユーザー")
