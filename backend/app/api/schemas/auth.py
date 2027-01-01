"""認証のスキーマ。API 設計 3-1。"""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field

from app.api.schemas.user import UsernameField, UserRead


class LoginRequest(BaseModel):
    # メールアドレスでもログインできるため、ユーザー名(最大64文字)ではなく
    # email 列の上限(255文字。`app/models/user.py`)に合わせる。
    username: str = Field(
        min_length=1, max_length=255, description="ユーザー名またはメールアドレス"
    )
    password: str = Field(min_length=1, max_length=1024)
    # reCAPTCHA未構成の環境では送られないため必須にしない（既定は空文字）。
    recaptcha_token: str = ""


class LoginResponse(BaseModel):
    """MFAが有効なユーザーは `mfa_required=True` となり、`user`/`csrf_token` は
    無い代わりに `challenge_token` を返す(この時点ではセッションを発行しない)。
    `mfa_required=False`（既定）なら、これまで通り `user`/`csrf_token` を返す。
    """

    mfa_required: bool = False
    challenge_token: str | None = Field(
        default=None, description="mfa_required=True のときだけ。POST /api/auth/login/mfa へ渡す"
    )
    trust_device_days: int | None = Field(
        default=None,
        description=(
            "mfa_required=True のときだけ。「この端末を記憶する」を選んだときに MFA の入力を"
            "省略できる日数（`MFA_TRUST_DEVICE_DAYS`）。画面の文言に使う"
        ),
    )
    user: UserRead | None = None
    csrf_token: str | None = Field(
        default=None,
        description=(
            "状態変更リクエストの X-CSRF-Token ヘッダに設定する値。"
            "同じ値が HttpOnly でない Cookie にも入る（double-submit）。"
        ),
    )


class MfaLoginRequest(BaseModel):
    challenge_token: str = Field(min_length=1)
    code: str = Field(min_length=1, max_length=32, description="TOTPの6桁、または復旧コード")
    remember_device: bool = Field(
        default=False,
        description="trueなら、既定30日間この端末でのMFAコード入力を省略する",
    )


class PermissionFlags(BaseModel):
    """権限フラグ。

    **フロントは Role 文字列で分岐せず、このフラグだけを見る**（UI 設計 1-5）。
    キーは `app.security.permissions.Permission` の値と 1 対 1 で対応する。
    `import` は Python の予約語なので、フィールド名と wire 名を分けている。
    """

    model_config = {"populate_by_name": True}

    manage_users: bool
    manage_projects: bool
    manage_datasets: bool
    edit_gtfs: bool
    import_: bool = Field(alias="import")
    export: bool
    apply_diff: bool
    use_routing: bool
    manage_realtime: bool
    view_audit: bool
    manage_settings: bool


class MeResponse(BaseModel):
    user: UserRead
    permissions: PermissionFlags
    # 管理者・編集者が MFA 未設定のとき true。フロントは /account/mfa へ
    # 誘導する。API 側でも特権操作は 403 になる（deps.get_auth_context）。
    mfa_enrollment_required: bool = False


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class PasswordChangeResponse(BaseModel):
    revoked_sessions: int = Field(description="パスワード変更に伴い失効させた他端末のセッション数")


class RoutingApiKeyRequest(BaseModel):
    """経路探索エンジン(GraphHopper)の API キーを登録する。"""

    api_key: str = Field(min_length=1, max_length=1024)


class PasswordResetRequestRequest(BaseModel):
    email: EmailStr
    recaptcha_token: str = ""


class PasswordResetRequestResponse(BaseModel):
    """アカウントの存在有無に関わらず常に同じ内容を返す（メール列挙の防止）。"""

    message: str = "アカウントが存在すれば、パスワード再設定メールを送信しました。"


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=1)
    new_password: str = Field(min_length=1, max_length=1024)


class PasswordResetConfirmResponse(BaseModel):
    revoked_sessions: int = Field(
        description="パスワードリセットに伴い失効させた全端末のセッション数"
    )


class SignupRequestRequest(BaseModel):
    email: EmailStr
    recaptcha_token: str = ""


class SignupRequestResponse(BaseModel):
    """アカウントの存在有無に関わらず常に同じ内容を返す（メール列挙の防止）。"""

    message: str = "確認メールを送信しました。メール内のリンクから登録を完了してください。"


class SignupConfirmRequest(BaseModel):
    token: str = Field(min_length=1)
    username: str = UsernameField
    password: str = Field(min_length=1, max_length=1024)
    organization_name: str = Field(min_length=1, max_length=255)


class MfaSetupResponse(BaseModel):
    provisioning_uri: str = Field(description="`otpauth://` URI。QRコードの描画はフロント側で行う")


class MfaConfirmRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class MfaConfirmResponse(BaseModel):
    recovery_codes: list[str] = Field(description="復旧コード。この応答でしか平文は見えない")


class MfaDisableRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)


class MfaTrustRevokeResponse(BaseModel):
    revoked: int = Field(description="解除した「この端末を記憶する」の件数")
