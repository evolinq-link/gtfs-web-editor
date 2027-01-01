"""認証。ログイン・ログアウト・セッション解決・パスワード変更。

Router は HTTP の入出力だけを担い、ここに判断を集約する（要件51-7）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError, UnauthenticatedError, ValidationError
from app.logging import get_logger
from app.models.user import User, UserSession
from app.repositories import session_repository, user_repository
from app.security import mfa_challenge, routing_key
from app.security.passwords import (
    hash_password,
    needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.security.rate_limit import (
    check_rate_limit,
    clear_rate_limit,
    login_rate_limit_key,
)
from app.security.tokens import generate_token, hash_token
from app.services import audit_service, mfa_service

logger = get_logger(__name__)


class InvalidCredentialsError(AppError):
    code = "INVALID_CREDENTIALS"
    http_status = 401
    # ユーザー名の存在有無を区別しない（設計書 I-1）。
    message = "ユーザー名またはパスワードが正しくありません。"


class AccountLockedError(AppError):
    code = "ACCOUNT_LOCKED"
    http_status = 401
    message = "ログインの失敗が続いたため、一時的にロックされています。"


class AccountInactiveError(AppError):
    code = "ACCOUNT_INACTIVE"
    http_status = 401
    message = "このアカウントは無効化されています。管理者に連絡してください。"


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: User
    session_token: str
    csrf_token: str
    expires_at: datetime
    # 「この端末を記憶する」を選んだ MFA ログイン成功時だけ入る。
    # 呼び出し側（router）がこれを見て信頼用 Cookie を発行する。
    trusted_device_token: str | None = None


@dataclass(frozen=True, slots=True)
class MfaRequired:
    """パスワードは合っていたが、MFAのコード入力が必要な状態。

    **この時点ではセッションを発行しない。** `challenge_token` は
    `mfa_challenge.py` が Redis に短時間だけ覚える一時トークンで、
    `complete_mfa_login` に渡すとログインの続きができる。
    """

    challenge_token: str


def _now() -> datetime:
    return datetime.now(UTC)


def _issue_session(
    session: Session,
    *,
    user: User,
    now: datetime,
    ip_address: str | None,
    user_agent: str | None,
    trusted_device_token: str | None = None,
) -> LoginResult:
    """セッションを作り、平文トークンを返す。

    平文トークンを返すのはこの 1 回だけである。DB には SHA-256 しか残らない
    （設計書 E-2）。`login`（MFA無し）と `complete_mfa_login`（MFA有り）の
    どちらも最終的にここへ合流する。
    """
    settings = get_settings()
    user.last_login_at = now

    session_token = generate_token()
    csrf_token = generate_token()
    expires_at = now + timedelta(hours=settings.session_ttl_hours)
    absolute_expires_at = now + timedelta(hours=settings.session_absolute_ttl_hours)

    session_repository.add(
        session,
        UserSession(
            user_id=user.id,
            token_hash=hash_token(session_token),
            expires_at=expires_at,
            absolute_expires_at=absolute_expires_at,
            user_agent=user_agent,
            ip_address=ip_address,
        ),
    )

    logger.info(
        "login succeeded",
        extra={"extra_fields": {"user_id": user.id, "role": user.role, "ip": ip_address}},
    )

    return LoginResult(
        user=user,
        session_token=session_token,
        csrf_token=csrf_token,
        expires_at=expires_at,
        trusted_device_token=trusted_device_token,
    )


def login(
    session: Session,
    *,
    username: str,
    password: str,
    ip_address: str | None,
    user_agent: str | None,
    trusted_device_token: str | None = None,
) -> LoginResult | MfaRequired:
    """ログイン(1段目: ユーザー名またはメールアドレス・パスワード)。

    `username` にはユーザー名・メールアドレスのどちらを入れてもよい
    （`user_repository.get_by_username_or_email` がユーザー名を優先して探す）。

    MFAが有効なユーザーでも、`trusted_device_token` が有効な「この端末を
    記憶する」Cookieであれば、MFAを省略してそのままセッションを発行する。
    MFAが有効かつ端末が信頼されていなければ、ここではセッションを発行せず
    `MfaRequired` を返す。ログインの完了は `complete_mfa_login` が行う。
    """
    settings = get_settings()
    now = _now()

    # レート制限は「ユーザーが存在するか」の判定より前に行う（DBに触れる前に
    # Redisだけで弾く）。後に置くと、存在しない識別子なら無制限に試行できて
    # しまう。キーは入力された生の文字列（ユーザー名 or メールアドレス）を
    # そのまま使う。同じアカウントをユーザー名/メールアドレスの両方から
    # 試すと2つの試行回数枠に分かれてしまうが、アカウント本体のロック
    # （`failed_login_count`/`locked_until`、こちらは常に解決済みのユーザー行
    # 単位でどちらの識別子から来ても共通に効く）が実質的な主防御であるため、
    # ここでの多少の緩さは許容する。
    rate_key = login_rate_limit_key(username, ip_address)
    check_rate_limit(
        rate_key,
        limit=settings.login_max_attempts,
        window_seconds=settings.login_lockout_minutes * 60,
    )

    user = user_repository.get_by_username_or_email(session, username)

    # 存在しないユーザーでも同等の処理時間になるようダミー検証を行う。
    # 応答時間の差でユーザー名の存在を推測されないようにする。
    if user is None:
        _dummy_verify(password)
        logger.info(
            "login failed: unknown username",
            extra={"extra_fields": {"username": username, "ip": ip_address}},
        )
        raise InvalidCredentialsError()

    verified_hash = user.password_hash
    if not verify_password(verified_hash, password):
        _register_failure(session, user, now)
        logger.info(
            "login failed: bad password",
            extra={"extra_fields": {"user_id": user.id, "ip": ip_address}},
        )
        raise InvalidCredentialsError()

    # 照合は重いのでロックの外で済ませ、ここから先は最新の行で判定・更新する。
    _lock_user(session, user)
    if user.password_hash != verified_hash and not verify_password(user.password_hash, password):
        # 照合中にパスワードが変更された。並行ログインによるハッシュの
        # 作り直しなら、新しいハッシュとも一致するのでそのまま進む。
        logger.info(
            "login failed: password changed during login",
            extra={"extra_fields": {"user_id": user.id, "ip": ip_address}},
        )
        raise InvalidCredentialsError()

    # ロック状態はパスワード検証後にだけ返し、ユーザー存在・ロック状態の
    # 列挙を防ぐ。ロック中でもパスワード照合の計算時間は同じにする。
    if user.locked_until is not None and user.locked_until > now:
        logger.info(
            "login rejected: account locked",
            extra={"extra_fields": {"user_id": user.id, "until": user.locked_until.isoformat()}},
        )
        raise AccountLockedError()

    # 有効性の確認はパスワード照合の後に行う。先に行うと、無効アカウントに
    # 対して「パスワードは合っている」という情報を与えてしまう。
    if not user.is_active:
        logger.info("login rejected: inactive", extra={"extra_fields": {"user_id": user.id}})
        raise AccountInactiveError()

    # パスワードは正しい。ロック状態と失敗回数はここで戻す
    # （MFAの有無に関わらず、パスワード自体は正しかったため）。
    user.failed_login_count = 0
    user.locked_until = None
    clear_rate_limit(rate_key)

    # Argon2 のパラメータが強化されていれば、この機会に作り直す。
    # 平文パスワードが手元にあるのはこの1段目だけなので、MFAの有無に
    # 関わらずここで行う。
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        logger.info("password rehashed", extra={"extra_fields": {"user_id": user.id}})

    # MFA 必須ロールは「この端末を記憶する」を使わせない。端末記憶は
    # 30 日間 MFA を省略できるため、管理者の必須化を実質的に無効化してしまう。
    mfa_required_for_role = user.role in settings.mfa_required_roles
    if user.mfa_enabled and (
        mfa_required_for_role
        or not mfa_service.is_device_trusted(session, user_id=user.id, token=trusted_device_token)
    ):
        challenge_token = mfa_challenge.create_challenge(user.id)
        logger.info("login requires mfa", extra={"extra_fields": {"user_id": user.id}})
        return MfaRequired(challenge_token=challenge_token)

    return _issue_session(session, user=user, now=now, ip_address=ip_address, user_agent=user_agent)


def complete_mfa_login(
    session: Session,
    *,
    challenge_token: str,
    code: str,
    ip_address: str | None,
    user_agent: str | None,
    remember_device: bool = False,
) -> LoginResult:
    """ログイン(2段目: MFAコード)。成功したらセッションを発行する。

    `remember_device=True` なら「この端末を記憶する」も登録し、
    `LoginResult.trusted_device_token` に平文トークンを載せる
    （呼び出し側の router が Cookie として設定する）。
    """
    user = mfa_service.verify_login(
        session, challenge_token=challenge_token, code=code, ip_address=ip_address
    )

    _lock_user(session, user)

    trusted_device_token = None
    # MFA 必須ロールでは端末記憶を発行しない（30 日間の MFA 省略を防ぐ）。
    if remember_device and user.role not in get_settings().mfa_required_roles:
        trusted_device_token = mfa_service.issue_trusted_device(
            session, user=user, ip_address=ip_address, user_agent=user_agent
        )

    return _issue_session(
        session,
        user=user,
        now=_now(),
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_device_token=trusted_device_token,
    )


def issue_session_for_new_account(
    session: Session, *, user: User, ip_address: str | None, user_agent: str | None
) -> LoginResult:
    """オンラインサインアップ完了直後の自動ログイン。

    `login()` を経由しないのは、パスワード検証がここでは意味を持たないため
    （アカウント作成そのものが、その場でのメール確認を経た本人確認になっている。
    `signup_service.confirm_signup` 参照）。新規アカウントにMFAは無いので
    `MfaRequired` に分岐する必要も無い。
    """
    return _issue_session(
        session, user=user, now=_now(), ip_address=ip_address, user_agent=user_agent
    )


def _dummy_verify(password: str) -> None:
    """存在しないユーザーに対しても Argon2 の計算時間を消費する。

    固定のダミーハッシュと照合する。結果は捨てる。
    """
    # Argon2id の妥当なフォーマットのダミー。存在しないユーザーでも
    # 実在ユーザーと同じ計算時間をかける。
    dummy_hash = (
        "$argon2id$v=19$m=65536,t=3,p=4$vUf8c+R5cUpFfGo9octfsg"
        "$Nn2PQuO9pg7WPq6tJSfolfrPy4GJcxQ7DOSI6am2WSk"
    )
    verify_password(dummy_hash, password)


def _lock_user(session: Session, user: User) -> None:
    """利用者の行をロックし、最新の値を読み直す。

    `users` は版数で楽観ロックしているため、同じ利用者が同時にログインすると、
    先に読んだ古い版のまま更新した側が StaleDataError になる。ログインは
    誰かの編集とぶつかったわけではないので、エラーにせず順番に処理する。
    行ロックだけでは読み込み済みの値が古いまま残るので、必ず読み直す。
    """
    session.refresh(user, with_for_update=True)


def _register_failure(session: Session, user: User, now: datetime) -> None:
    """失敗回数を加算し、上限に達したらロックする。

    **ここで commit する。** この直後に呼び出し側が
    `InvalidCredentialsError` を投げ、リクエストは失敗として終わる。
    `get_db` は例外時にロールバックするため、flush だけでは失敗回数が
    永続化されず、**アカウントロックが永久に発動しない**。

    「リクエストは失敗させるが、失敗した事実は記録する」という、
    1 リクエスト = 1 トランザクションの原則から外れる数少ないケースである。
    この時点で未コミットの変更は失敗カウンタとロック期限だけなので、
    中途半端な状態が残る心配はない。
    """
    settings = get_settings()
    # 同時リクエストで失敗回数が失われないよう、ユーザー行をロックして更新する。
    _lock_user(session, user)
    user.failed_login_count += 1

    if user.failed_login_count >= settings.login_max_attempts:
        user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
        user.failed_login_count = 0
        logger.warning(
            "account locked after repeated failures",
            extra={
                "extra_fields": {
                    "user_id": user.id,
                    "lockout_minutes": settings.login_lockout_minutes,
                }
            },
        )

    session.commit()


def resolve_session(session: Session, token: str | None) -> tuple[User, UserSession]:
    """Cookie のトークンから利用者を解決する。

    有効でなければ UnauthenticatedError。以下すべてを 401 として扱い、
    理由を応答で区別しない（攻撃者に状態を教えない）。
    """
    if not token:
        raise UnauthenticatedError()

    user_session = session_repository.get_by_token_hash(session, hash_token(token))
    if user_session is None:
        raise UnauthenticatedError()

    now = _now()
    if (
        user_session.revoked_at is not None
        or user_session.expires_at <= now
        or user_session.absolute_expires_at <= now
    ):
        raise UnauthenticatedError()

    user = user_session.user
    if not user.is_active:
        # 無効化されたユーザーの生きているセッションを即座に無効にする。
        session_repository.revoke(session, user_session, now)
        raise UnauthenticatedError()

    # スライディング延長。絶対期限は超えない。
    settings = get_settings()
    session_repository.touch(
        session,
        user_session,
        now,
        now + timedelta(hours=settings.session_ttl_hours),
    )

    return user, user_session


def logout(session: Session, user_session: UserSession) -> None:
    session_repository.revoke(session, user_session, _now())
    logger.info("logout", extra={"extra_fields": {"user_id": user_session.user_id}})


def change_own_password(
    session: Session,
    *,
    user: User,
    current_session_id: str,
    current_password: str,
    new_password: str,
) -> int:
    """自分のパスワードを変更し、他の全セッションを失効させる。

    戻り値は失効させたセッション数。他端末が乗っ取られていた場合に、
    パスワード変更で追い出せることが重要である。
    """
    if not verify_password(user.password_hash, current_password):
        logger.info(
            "password change rejected: wrong current password",
            extra={"extra_fields": {"user_id": user.id}},
        )
        raise InvalidCredentialsError("現在のパスワードが正しくありません。")

    if current_password == new_password:
        raise ValidationError(
            "新しいパスワードが現在のものと同じです。",
            details=[
                {
                    "field": "new_password",
                    "code": "SAME_AS_CURRENT",
                    "message": "現在と異なるパスワードを設定してください。",
                }
            ],
        )

    validate_password_strength(new_password)

    user.password_hash = hash_password(new_password)
    revoked = session_repository.revoke_all_for_user(
        session, user.id, _now(), except_session_id=current_session_id
    )
    revoked_devices = mfa_service.revoke_all_trusted_devices(session, user_id=user.id)
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="パスワードを変更",
        after={"sessions_revoked": revoked, "trusted_devices_revoked": revoked_devices},
    )

    logger.info(
        "password changed",
        extra={"extra_fields": {"user_id": user.id, "revoked_sessions": revoked}},
    )
    return revoked


def set_routing_api_key(session: Session, *, user: User, api_key: str) -> None:
    """自分の経路探索エンジン(GraphHopper)API キーを設定する。

    パスワードと違い version（楽観ロック）は求めない。自分のアカウントの
    単純な設定値であり、他者と競合する余地が実質無いため（パスワード変更が
    version 不要なのと同じ理由）。
    """
    user.routing_api_key_encrypted = routing_key.encrypt_api_key(api_key)
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="経路探索 API キーを設定",
        after={"routing_api_key": "set"},
    )
    session.flush()
    logger.info("routing api key set", extra={"extra_fields": {"user_id": user.id}})


def clear_routing_api_key(session: Session, *, user: User) -> None:
    user.routing_api_key_encrypted = None
    audit_service.record(
        session,
        action="UPDATE",
        actor=user,
        entity_type="users",
        entity_id=user.id,
        summary="経路探索 API キーを削除",
        after={"routing_api_key": None},
    )
    session.flush()
    logger.info("routing api key cleared", extra={"extra_fields": {"user_id": user.id}})
