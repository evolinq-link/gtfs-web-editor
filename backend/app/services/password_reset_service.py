"""セルフサービス パスワードリセット。API 設計 3-1 の拡張。

管理者による手動リセット(`user_service.reset_password`)とは別の、
未ログインの利用者が自分でパスワードを変えられる経路。メール送信を
はさむため、`request_reset` と `confirm_reset` の2段階に分かれる。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ValidationError
from app.logging import get_logger
from app.models.user import PasswordResetToken, User
from app.repositories import session_repository, user_repository
from app.security.passwords import hash_password, validate_password_strength
from app.security.rate_limit import check_rate_limit, password_reset_rate_limit_key
from app.security.tokens import generate_token, hash_token
from app.services import audit_service, mfa_service

logger = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def request_reset(
    session: Session, *, email: str, ip_address: str | None
) -> tuple[User, str] | None:
    """パスワードリセットを要求する。

    戻り値は「メールを送るべきか」を呼び出し側(Celeryタスクを積む router)へ
    伝えるためのものであり、HTTP応答には使わない。**応答は常に同一にする**
    （メールアドレスの存在有無を漏らさない。`auth_service.login` が
    不明なユーザー名でも同じメッセージを返すのと同じ哲学）。

    レート制限は実在確認より前に行う。存在しないメールアドレスなら
    無制限に試行できてしまう、という穴を作らないため（`auth_service.login`
    と同じ順序）。
    """
    settings = get_settings()
    rate_key = password_reset_rate_limit_key(email, ip_address)
    check_rate_limit(
        rate_key,
        limit=settings.password_reset_max_requests,
        window_seconds=settings.password_reset_window_minutes * 60,
    )

    user = user_repository.get_by_email(session, email)
    if user is None or not user.is_active:
        logger.info(
            "password reset requested: no matching active account",
            extra={"extra_fields": {"ip": ip_address}},
        )
        return None

    token = generate_token()
    now = _now()
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now + timedelta(minutes=settings.password_reset_token_ttl_minutes),
            ip_address=ip_address,
        )
    )
    session.flush()

    logger.info(
        "password reset token issued",
        extra={"extra_fields": {"user_id": user.id, "ip": ip_address}},
    )
    return user, token


def build_reset_email(user: User, token: str) -> tuple[str, str]:
    """メールの件名・本文を組み立てる。`app.jobs.tasks` から呼ぶ。

    絶対URLの組み立てに `public_base_url` を使う(同一オリジン配信のため、
    アプリは他に「自分のURL」を持っていない)。未設定のままメールを送ると
    利用者が開けないリンクを送ることになるため、設定漏れは呼び出し側
    （`app.config.Settings._check_consistency` 等）で防ぐことが望ましいが、
    ここでは空文字のまま連結しても壊れたリンクになるだけで実害は無い。
    """
    settings = get_settings()
    reset_url = f"{settings.public_base_url.rstrip('/')}/reset-password?token={token}"
    subject = f"【{settings.app_name}】パスワード再設定"
    body = (
        f"{user.username} 様\n\n"
        "パスワード再設定のリクエストを受け付けました。以下のリンクから"
        f"{settings.password_reset_token_ttl_minutes}分以内に新しいパスワードを設定してください。\n\n"
        f"{reset_url}\n\n"
        "このメールに心当たりが無い場合は、何もせずこのメールを破棄してください。"
        "パスワードは変更されません。\n"
    )
    return subject, body


def confirm_reset(session: Session, *, token: str, new_password: str) -> int:
    """トークンを検証してパスワードを変更する。戻り値は失効させたセッション数。"""
    reset_token = session.scalars(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token))
    ).one_or_none()

    if reset_token is None or reset_token.used_at is not None:
        raise ValidationError(
            "このリンクは無効です。もう一度パスワードリセットをお試しください。",
            details=[
                {"field": "token", "code": "RESET_TOKEN_INVALID", "message": "無効なトークン"}
            ],
        )

    if reset_token.expires_at <= _now():
        raise ValidationError(
            "このリンクの有効期限が切れています。もう一度パスワードリセットをお試しください。",
            details=[{"field": "token", "code": "RESET_TOKEN_EXPIRED", "message": "期限切れ"}],
        )

    validate_password_strength(new_password)

    user = user_repository.get_by_id(session, reset_token.user_id)
    if user is None:
        # ユーザーが削除されることは無い(論理削除のみ)が、型上はあり得るため
        # 防御的に扱う。
        raise ValidationError(
            "このリンクは無効です。もう一度パスワードリセットをお試しください。",
            details=[
                {"field": "token", "code": "RESET_TOKEN_INVALID", "message": "無効なトークン"}
            ],
        )

    now = _now()
    user.password_hash = hash_password(new_password)
    user.failed_login_count = 0
    user.locked_until = None
    reset_token.used_at = now
    session.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )

    # 保存していないセッションが乗っ取られていた可能性があるため、
    # 自分のセッションという概念が無いこの経路では全セッションを落とす
    # （管理者による `user_service.reset_password` と同じ副作用）。
    revoked = session_repository.revoke_all_for_user(session, user.id, now)
    revoked_devices = mfa_service.revoke_all_trusted_devices(session, user_id=user.id)
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="メールでパスワードを再設定",
        after={"sessions_revoked": revoked, "trusted_devices_revoked": revoked_devices},
    )
    session.flush()

    logger.info(
        "password reset via email",
        extra={"extra_fields": {"user_id": user.id, "revoked_sessions": revoked}},
    )
    return revoked
