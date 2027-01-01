"""認証エンドポイント。API 設計 3-1。

Cookie の設定と削除はここで行う。Service は HTTP を知らない。
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.deps import CurrentAuth, DbSession, get_client_ip
from app.api.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MeResponse,
    MfaConfirmRequest,
    MfaConfirmResponse,
    MfaDisableRequest,
    MfaLoginRequest,
    MfaSetupResponse,
    MfaTrustRevokeResponse,
    PasswordChangeRequest,
    PasswordChangeResponse,
    PasswordResetConfirmRequest,
    PasswordResetConfirmResponse,
    PasswordResetRequestRequest,
    PasswordResetRequestResponse,
    PermissionFlags,
    RoutingApiKeyRequest,
    SignupConfirmRequest,
    SignupRequestRequest,
    SignupRequestResponse,
)
from app.api.schemas.user import user_read
from app.config import Settings, get_settings
from app.integrations.email import SesNotConfiguredError
from app.integrations.recaptcha import RecaptchaVerificationFailedError, get_recaptcha_client
from app.logging import get_logger
from app.security.permissions import permission_map
from app.services import auth_service, mfa_service, password_reset_service, signup_service

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = get_logger(__name__)


def _set_session_cookies(
    response: Response, settings: Settings, *, session_token: str, csrf_token: str
) -> None:
    """セッション Cookie と CSRF Cookie を設定する。

    セッションは HttpOnly（JS から読めない）。CSRF は JS が読んでヘッダへ
    載せる必要があるため HttpOnly にしない。JS から読める Cookie に秘密を
    置くのは、CSRF が防ぐのが「別オリジンからの誘導」であり、攻撃者は
    その Cookie を読めないためである（設計書 I-1）。
    """
    max_age = settings.session_ttl_hours * 3600

    response.set_cookie(
        settings.session_cookie_name,
        session_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    for name in (settings.session_cookie_name, settings.csrf_cookie_name):
        response.delete_cookie(
            name,
            path="/",
            secure=settings.cookie_secure,
            samesite=settings.session_cookie_samesite,
        )


def _set_trust_cookie(response: Response, settings: Settings, *, token: str) -> None:
    """「この端末を記憶する」の Cookie。JS からは読ませない（HttpOnly）。

    セッションCookieと違い、ログアウトしても消さない
    （記憶自体はログアウト/再ログインをまたいで有効であるべきため）。
    """
    response.set_cookie(
        settings.mfa_trust_cookie_name,
        token,
        max_age=settings.mfa_trust_device_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def _verify_recaptcha(token: str, ip_address: str | None) -> None:
    """未ログイン向けエンドポイント（ログイン・サインアップ要求・パスワード
    リセット要求）の共通スパム対策。

    **未構成の環境では要求しない。** `recaptcha_configured` が False の間は
    何もせず先へ進む（開発環境等でreCAPTCHAの鍵を用意していなくても
    今まで通り使える）。

    **Google側に到達できない場合はフェイルオープンする。** `verify()` が
    `None`（通信エラー）を返したときは検証をスキップして先へ進む
    （`security/rate_limit.py` がRedis障害時に認証を止めないのと同じ理由。
    可用性を対策の完全性より優先する）。トークンが実際に不正・期限切れ
    （`False`）の場合だけ明確に拒否する。
    """
    if not get_settings().recaptcha_configured:
        return

    result = get_recaptcha_client().verify(token, remote_ip=ip_address)
    if result is False:
        raise RecaptchaVerificationFailedError()


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="ログイン",
    responses={
        400: {"description": "RECAPTCHA_FAILED"},
        401: {"description": "INVALID_CREDENTIALS / ACCOUNT_LOCKED / ACCOUNT_INACTIVE"},
        429: {"description": "RATE_LIMITED"},
    },
)
def login(
    payload: LoginRequest, request: Request, response: Response, db: DbSession
) -> LoginResponse:
    settings = get_settings()
    ip_address = get_client_ip(request)
    _verify_recaptcha(payload.recaptcha_token, ip_address)

    result = auth_service.login(
        db,
        username=payload.username,
        password=payload.password,
        ip_address=ip_address,
        user_agent=request.headers.get("user-agent"),
        trusted_device_token=request.cookies.get(settings.mfa_trust_cookie_name),
    )

    if isinstance(result, auth_service.MfaRequired):
        # **セッションを発行しない。** MFAコードの入力は POST /api/auth/login/mfa
        # で行う（`challenge_token` はセッションの代わりにならない）。
        return LoginResponse(
            mfa_required=True,
            challenge_token=result.challenge_token,
            trust_device_days=settings.mfa_trust_device_days,
        )

    _set_session_cookies(
        response,
        settings,
        session_token=result.session_token,
        csrf_token=result.csrf_token,
    )

    return LoginResponse(
        user=user_read(result.user),
        csrf_token=result.csrf_token,
    )


@router.post(
    "/login/mfa",
    response_model=LoginResponse,
    summary="ログイン（MFAコード）",
    responses={
        401: {"description": "INVALID_MFA_CODE / MFA_CHALLENGE_INVALID"},
        429: {"description": "RATE_LIMITED"},
    },
)
def login_mfa(
    payload: MfaLoginRequest, request: Request, response: Response, db: DbSession
) -> LoginResponse:
    """ログインの2段目。`POST /api/auth/login` が返した `challenge_token` を使う。

    `remember_device: true` を送ると、以後
    `settings.mfa_trust_device_days`(既定30日)はこの端末でのMFA入力を省略する。
    """
    settings = get_settings()

    result = auth_service.complete_mfa_login(
        db,
        challenge_token=payload.challenge_token,
        code=payload.code,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        remember_device=payload.remember_device,
    )

    _set_session_cookies(
        response,
        settings,
        session_token=result.session_token,
        csrf_token=result.csrf_token,
    )
    if result.trusted_device_token is not None:
        _set_trust_cookie(response, settings, token=result.trusted_device_token)

    return LoginResponse(
        user=user_read(result.user),
        csrf_token=result.csrf_token,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="ログアウト")
def logout(auth: CurrentAuth, response: Response, db: DbSession) -> Response:
    auth_service.logout(db, auth.session)
    _clear_session_cookies(response, get_settings())
    # **注入された `response` をそのまま返す。** 新しい `Response` を作って
    # 返すと、直前に `delete_cookie` した Set-Cookie ヘッダがそちらへ引き継がれず
    # 消える（FastAPI は戻り値の Response をそのまま使うため）。
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=MeResponse, summary="自分の情報と権限")
def me(auth: CurrentAuth) -> MeResponse:
    """権限はフラグとして返す。

    フロントに Role 文字列で分岐させないための契約である（UI 設計 1-5）。
    """
    settings = get_settings()
    return MeResponse(
        user=user_read(auth.user),
        permissions=PermissionFlags.model_validate(permission_map(auth.user.role)),
        mfa_enrollment_required=(
            auth.user.role in settings.mfa_required_roles and not auth.user.mfa_enabled
        ),
    )


@router.post(
    "/password",
    response_model=PasswordChangeResponse,
    summary="自分のパスワードを変更",
    responses={
        401: {"description": "INVALID_CREDENTIALS"},
        422: {"description": "VALIDATION_ERROR"},
    },
)
def change_password(
    payload: PasswordChangeRequest, auth: CurrentAuth, db: DbSession
) -> PasswordChangeResponse:
    """変更すると**他の全端末のセッションを失効させる**。

    乗っ取られた端末をパスワード変更で追い出せることが重要である。
    現在のセッションだけは残すので、操作中の画面はそのまま使える。
    """
    revoked = auth_service.change_own_password(
        db,
        user=auth.user,
        current_session_id=auth.session.id,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    return PasswordChangeResponse(revoked_sessions=revoked)


@router.put(
    "/routing-key",
    response_model=MeResponse,
    summary="経路探索エンジン(GraphHopper)の API キーを設定",
    description=(
        "**利用者ごとの設定。** 1つの鍵を全テナントで共有すると、無料枠・"
        "レート制限を奪い合うため、各自の GraphHopper アカウントで取得した"
        "鍵を登録する。キー自体は応答に含めない（書き込み専用、パスワードと"
        "同じ扱い）。"
    ),
)
def set_routing_api_key(
    payload: RoutingApiKeyRequest, auth: CurrentAuth, db: DbSession
) -> MeResponse:
    auth_service.set_routing_api_key(db, user=auth.user, api_key=payload.api_key)
    return MeResponse(
        user=user_read(auth.user),
        permissions=PermissionFlags.model_validate(permission_map(auth.user.role)),
    )


@router.delete(
    "/routing-key",
    response_model=MeResponse,
    summary="経路探索エンジンの API キーを削除",
)
def clear_routing_api_key(auth: CurrentAuth, db: DbSession) -> MeResponse:
    auth_service.clear_routing_api_key(db, user=auth.user)
    return MeResponse(
        user=user_read(auth.user),
        permissions=PermissionFlags.model_validate(permission_map(auth.user.role)),
    )


def _enqueue_password_reset_email(user_id: int, token: str) -> None:
    """Celery へ積む。`imports.py::_enqueue_download` と同じ型
    （import は関数内で行う。Celery app の読み込みで設定が確定するため）。
    """
    from app.jobs.tasks import send_password_reset_email

    send_password_reset_email.delay(user_id, token)


@router.post(
    "/password-reset/request",
    response_model=PasswordResetRequestResponse,
    summary="パスワードリセットを要求（メール送信）",
    responses={
        400: {"description": "RECAPTCHA_FAILED"},
        429: {"description": "RATE_LIMITED"},
        503: {"description": "MAIL_NOT_CONFIGURED"},
    },
)
def request_password_reset(
    payload: PasswordResetRequestRequest, request: Request, db: DbSession
) -> PasswordResetRequestResponse:
    """未ログイン前提。**応答はアカウントの存在有無に関わらず常に同一**
    （メール列挙の防止。`security/csrf.py` の `EXEMPT_PATHS` にも登録している）。
    """
    ip_address = get_client_ip(request)
    _verify_recaptcha(payload.recaptcha_token, ip_address)

    if not get_settings().ses_configured:
        raise SesNotConfiguredError()

    result = password_reset_service.request_reset(db, email=payload.email, ip_address=ip_address)
    if result is not None:
        user, token = result
        try:
            _enqueue_password_reset_email(user.id, token)
        except Exception:
            logger.exception(
                "failed to enqueue password reset email",
                extra={"extra_fields": {"user_id": user.id}},
            )

    return PasswordResetRequestResponse()


@router.post(
    "/password-reset/confirm",
    response_model=PasswordResetConfirmResponse,
    summary="パスワードリセットを完了",
    responses={
        422: {"description": "VALIDATION_ERROR（RESET_TOKEN_INVALID / RESET_TOKEN_EXPIRED）"},
    },
)
def confirm_password_reset(
    payload: PasswordResetConfirmRequest, db: DbSession
) -> PasswordResetConfirmResponse:
    revoked = password_reset_service.confirm_reset(
        db, token=payload.token, new_password=payload.new_password
    )
    return PasswordResetConfirmResponse(revoked_sessions=revoked)


def _enqueue_signup_email(email: str, token: str) -> None:
    """Celery へ積む。`_enqueue_password_reset_email` と同じ型。"""
    from app.jobs.tasks import send_signup_verification_email

    send_signup_verification_email.delay(email, token)


@router.post(
    "/signup/request",
    response_model=SignupRequestResponse,
    summary="オンラインサインアップを要求（確認メール送信）",
    responses={
        400: {"description": "RECAPTCHA_FAILED"},
        429: {"description": "RATE_LIMITED"},
        503: {"description": "MAIL_NOT_CONFIGURED"},
    },
)
def request_signup(
    payload: SignupRequestRequest, request: Request, db: DbSession
) -> SignupRequestResponse:
    """未ログイン前提。**応答はアカウントの存在有無に関わらず常に同一**
    （メール列挙の防止。`security/csrf.py` の `EXEMPT_PATHS` にも登録している）。
    """
    ip_address = get_client_ip(request)
    _verify_recaptcha(payload.recaptcha_token, ip_address)

    if not get_settings().ses_configured:
        raise SesNotConfiguredError()

    token = signup_service.request_signup(db, email=payload.email, ip_address=ip_address)
    if token is not None:
        try:
            _enqueue_signup_email(payload.email, token)
        except Exception:
            logger.exception("failed to enqueue signup verification email")

    return SignupRequestResponse()


@router.post(
    "/signup/confirm",
    response_model=LoginResponse,
    summary="オンラインサインアップを完了（アカウント作成 + 自動ログイン）",
    responses={
        422: {"description": "VALIDATION_ERROR（SIGNUP_TOKEN_INVALID / SIGNUP_TOKEN_EXPIRED）"},
        409: {"description": "DUPLICATE_USERNAME / DUPLICATE_EMAIL"},
    },
)
def confirm_signup(
    payload: SignupConfirmRequest, request: Request, response: Response, db: DbSession
) -> LoginResponse:
    """User・空のProject・ProjectMember(owner)をまとめて作り、そのまま自動ログインする。

    MFAは新規アカウントに無いため、`login()`と違い`mfa_required`の分岐は無い。
    """
    settings = get_settings()

    user = signup_service.confirm_signup(
        db,
        token=payload.token,
        username=payload.username,
        password=payload.password,
        organization_name=payload.organization_name,
    )
    result = auth_service.issue_session_for_new_account(
        db,
        user=user,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )

    _set_session_cookies(
        response, settings, session_token=result.session_token, csrf_token=result.csrf_token
    )

    return LoginResponse(user=user_read(result.user), csrf_token=result.csrf_token)


@router.post(
    "/mfa/setup",
    response_model=MfaSetupResponse,
    summary="MFAの設定を開始",
    responses={409: {"description": "MFA_ALREADY_ENABLED"}},
)
def start_mfa_setup(auth: CurrentAuth, db: DbSession) -> MfaSetupResponse:
    """QRコードの元になる `otpauth://` URI を返す。まだ有効化はしない
    （`POST /api/auth/mfa/confirm` でコードが正しいことを確認してから）。
    """
    uri = mfa_service.start_setup(db, user=auth.user)
    return MfaSetupResponse(provisioning_uri=uri)


@router.post(
    "/mfa/confirm",
    response_model=MfaConfirmResponse,
    summary="MFAを有効化",
    responses={
        401: {"description": "INVALID_MFA_CODE"},
        409: {"description": "MFA_SETUP_NOT_STARTED"},
    },
)
def confirm_mfa_setup(
    payload: MfaConfirmRequest, auth: CurrentAuth, db: DbSession
) -> MfaConfirmResponse:
    """復旧コードは**この応答でしか平文が見えない**。フロントで必ず保存を促す。"""
    codes = mfa_service.confirm_setup(db, user=auth.user, code=payload.code)
    return MfaConfirmResponse(recovery_codes=codes)


@router.post(
    "/mfa/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="MFAを無効化",
    responses={401: {"description": "INVALID_CREDENTIALS"}},
)
def disable_mfa(payload: MfaDisableRequest, auth: CurrentAuth, db: DbSession) -> Response:
    """現在のパスワードでの再確認を要求する（`change_password` と同じ理由）。"""
    mfa_service.disable(db, user=auth.user, current_password=payload.current_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/mfa/trust/revoke-all",
    response_model=MfaTrustRevokeResponse,
    summary="「この端末を記憶する」をすべて解除",
)
def revoke_all_trusted_devices(
    auth: CurrentAuth, response: Response, db: DbSession
) -> MfaTrustRevokeResponse:
    """全端末の記憶を解除する。次回以降どの端末でもMFAコード入力が必要になる。

    今この端末を含めて解除するため、この端末の信頼Cookieも削除する。
    """
    revoked = mfa_service.revoke_own_trusted_devices(db, user=auth.user)
    settings = get_settings()
    response.delete_cookie(
        settings.mfa_trust_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
    )
    return MfaTrustRevokeResponse(revoked=revoked)
