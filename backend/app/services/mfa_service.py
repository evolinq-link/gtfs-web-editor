"""MFA(TOTP)。全員がオプションで有効化できる(必須化はしない)。

ログインの2段目(コード検証)は `auth_service.complete_mfa_login` から呼ばれる
（セッション発行は `auth_service.py` の責務のまま。ここでは検証だけを行う）。
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError, ConflictError
from app.logging import get_logger
from app.models.user import MfaRecoveryCode, MfaTrustedDevice, User
from app.repositories import user_repository
from app.security import mfa_challenge, totp
from app.security.passwords import verify_password
from app.security.rate_limit import check_rate_limit, clear_rate_limit, mfa_verify_rate_limit_key
from app.security.tokens import generate_token, hash_token
from app.services import audit_service

logger = get_logger(__name__)


class MfaAlreadyEnabledError(ConflictError):
    code = "MFA_ALREADY_ENABLED"
    message = "既にMFAが有効です。無効化してから設定し直してください。"


class MfaSetupNotStartedError(ConflictError):
    code = "MFA_SETUP_NOT_STARTED"
    message = "先にMFAの設定を開始してください。"


class InvalidMfaCodeError(AppError):
    code = "INVALID_MFA_CODE"
    http_status = 401
    message = "確認コードが正しくありません。"


class MfaChallengeInvalidError(AppError):
    code = "MFA_CHALLENGE_INVALID"
    http_status = 401
    message = "セッションの有効期限が切れました。もう一度ログインしてください。"


class WrongCurrentPasswordError(AppError):
    """MFA無効化の再確認。`auth_service.InvalidCredentialsError` と同じ
    `code`/`http_status`(意味は同一)だが、循環 import を避けるためこの
    モジュール内で独立に定義する。値だけがワイヤ契約なので問題ない。
    """

    code = "INVALID_CREDENTIALS"
    http_status = 401
    message = "現在のパスワードが正しくありません。"


def start_setup(session: Session, *, user: User) -> str:
    """設定を開始し、認証アプリ用の `otpauth://` URI を返す。

    まだ `mfa_enabled` にはしない（`confirm_setup` でコードが正しいことを
    確認できて初めて有効化する。読み取れないQRを登録して詰む事故を防ぐ）。
    """
    if user.mfa_enabled:
        raise MfaAlreadyEnabledError()

    secret = totp.generate_secret()
    user.mfa_secret_encrypted = totp.encrypt_secret(secret)
    session.flush()

    logger.info("mfa setup started", extra={"extra_fields": {"user_id": user.id}})
    return totp.provisioning_uri(secret, email=user.email)


def confirm_setup(session: Session, *, user: User, code: str) -> list[str]:
    """確認コードが正しければMFAを有効化し、復旧コードを発行する。

    復旧コードの**平文はこの戻り値でしか見えない**。DBにはハッシュのみ残る
    （`security/tokens.py::hash_token` を流用。ランダム値なので遅いハッシュは
    不要 — `PasswordResetToken` と同じ理由）。
    """
    if user.mfa_secret_encrypted is None:
        raise MfaSetupNotStartedError()

    secret = totp.decrypt_secret(user.mfa_secret_encrypted)
    if not totp.verify_code(secret, code):
        raise InvalidMfaCodeError()

    user.mfa_enabled = True

    settings = get_settings()
    plain_codes = [secrets.token_hex(5) for _ in range(settings.mfa_recovery_code_count)]
    for plain in plain_codes:
        session.add(MfaRecoveryCode(user_id=user.id, code_hash=hash_token(plain)))
    session.flush()
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="MFA を有効化",
        before={"mfa_enabled": False},
        after={"mfa_enabled": True},
    )

    logger.info("mfa enabled", extra={"extra_fields": {"user_id": user.id}})
    return plain_codes


def disable(session: Session, *, user: User, current_password: str) -> None:
    """MFAを無効化する。現在のパスワードでの再確認を要求する

    （`auth_service.change_own_password` と同じ理由。乗っ取られたセッションから
    ログインの二段目を勝手に外されないようにする）。

    「この端末を記憶する」の登録も全て失効させる。MFAを再度有効化したときに
    古い信頼が残っていて、また設定もしていない端末でコード入力が省略される
    ことがないようにするため。
    """
    if not verify_password(user.password_hash, current_password):
        raise WrongCurrentPasswordError()

    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    session.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    revoked = revoke_all_trusted_devices(session, user_id=user.id)
    session.flush()
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="MFA を無効化",
        before={"mfa_enabled": True},
        after={"mfa_enabled": False, "trusted_devices_revoked": revoked},
    )

    logger.info("mfa disabled", extra={"extra_fields": {"user_id": user.id}})


def verify_login(
    session: Session, *, challenge_token: str, code: str, ip_address: str | None
) -> User:
    """ログイン2段目のコード検証。TOTP → 復旧コードの順で試す。

    成功時だけチャレンジを消費する。失敗しても消費しない(コードの
    打ち間違いだけで最初からログインし直させない)。有効期限とレート制限が
    再試行の上限を決める。
    """
    user_id = mfa_challenge.resolve_challenge(challenge_token)
    if user_id is None:
        raise MfaChallengeInvalidError()

    settings = get_settings()
    rate_key = mfa_verify_rate_limit_key(user_id, ip_address)
    check_rate_limit(
        rate_key,
        limit=settings.mfa_max_verify_attempts,
        window_seconds=settings.mfa_challenge_ttl_minutes * 60,
    )

    user = user_repository.get_by_id(session, user_id)
    if user is None or not user.mfa_enabled or user.mfa_secret_encrypted is None:
        # MFAが設定変更で無効化された直後などに備えた防御。通常は起こらない。
        mfa_challenge.consume_challenge(challenge_token)
        raise MfaChallengeInvalidError()

    secret = totp.decrypt_secret(user.mfa_secret_encrypted)
    step = totp.verify_code_step(secret, code)
    if step is not None:
        # 同じ TOTP コードの再利用を拒否する（有効ウィンドウ全体をカバー）。
        window_ttl = (settings.mfa_totp_window * 2 + 1) * 30
        if not mfa_challenge.consume_totp_step(user.id, step, ttl_seconds=window_ttl):
            logger.info(
                "mfa verify failed: replayed totp step",
                extra={"extra_fields": {"user_id": user.id}},
            )
            raise InvalidMfaCodeError()
        if not mfa_challenge.consume_challenge(challenge_token):
            raise MfaChallengeInvalidError()
        clear_rate_limit(rate_key)
        return user

    recovery = session.scalars(
        select(MfaRecoveryCode).where(
            MfaRecoveryCode.user_id == user.id,
            MfaRecoveryCode.code_hash == hash_token(code),
            MfaRecoveryCode.used_at.is_(None),
        )
    ).one_or_none()
    if recovery is not None:
        now = datetime.now(UTC)
        consumed = session.execute(
            update(MfaRecoveryCode)
            .where(
                MfaRecoveryCode.id == recovery.id,
                MfaRecoveryCode.used_at.is_(None),
            )
            .values(used_at=now)
        )
        if getattr(consumed, "rowcount", 0) == 1:
            session.flush()
            if not mfa_challenge.consume_challenge(challenge_token):
                raise MfaChallengeInvalidError()
            clear_rate_limit(rate_key)
            logger.info("mfa login via recovery code", extra={"extra_fields": {"user_id": user.id}})
            return user

    logger.info("mfa verify failed", extra={"extra_fields": {"user_id": user.id}})
    raise InvalidMfaCodeError()


def is_device_trusted(session: Session, *, user_id: int, token: str | None) -> bool:
    """「この端末を記憶する」で発行したCookieがまだ有効かどうか。

    有効なら最終確認時刻を更新する。無効化・失効・別ユーザーのトークンは
    すべて「信頼されていない」として扱う（理由を区別しない。MFAを求める
    側へフォールバックするだけなので、区別する意味が無い）。
    """
    if not token:
        return False

    device = session.scalars(
        select(MfaTrustedDevice).where(MfaTrustedDevice.token_hash == hash_token(token))
    ).one_or_none()
    if device is None or device.revoked_at is not None or device.user_id != user_id:
        return False
    if device.expires_at <= datetime.now(UTC):
        return False

    device.last_seen_at = datetime.now(UTC)
    return True


def issue_trusted_device(
    session: Session, *, user: User, ip_address: str | None, user_agent: str | None
) -> str:
    """「この端末を記憶する」を登録する。平文トークンはCookieに入れる用に返す。

    ログインのMFAコード検証(2段目)を、利用者が明示的にオプトインしたときだけ
    呼ばれる（既定はオプトインしない）。
    """
    settings = get_settings()
    token = generate_token()
    now = datetime.now(UTC)
    session.add(
        MfaTrustedDevice(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now + timedelta(days=settings.mfa_trust_device_days),
            user_agent=user_agent,
            ip_address=ip_address,
        )
    )
    session.flush()

    logger.info("mfa trusted device registered", extra={"extra_fields": {"user_id": user.id}})
    return token


def revoke_all_trusted_devices(session: Session, *, user_id: int) -> int:
    """記憶している端末をすべて失効させる。戻り値は失効させた件数。"""
    statement = (
        update(MfaTrustedDevice)
        .where(MfaTrustedDevice.user_id == user_id, MfaTrustedDevice.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    # session.execute は Result を返す型付けだが、UPDATE では実体は
    # CursorResult であり rowcount を持つ（session_repository.py と同じ理由）。
    result = cast("CursorResult[Any]", session.execute(statement))
    return result.rowcount


def revoke_own_trusted_devices(session: Session, *, user: User) -> int:
    """利用者自身の操作で記憶している端末をすべて失効させ、監査ログに残す。

    `disable` からの失効は、MFA 無効化の記録に含める。
    """
    revoked = revoke_all_trusted_devices(session, user_id=user.id)
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="記憶している端末をすべて解除",
        after={"trusted_devices_revoked": revoked},
    )
    return revoked
