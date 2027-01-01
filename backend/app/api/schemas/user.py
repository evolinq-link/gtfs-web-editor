"""ユーザー関連のスキーマ。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

Role = Literal["admin", "editor", "viewer"]

UsernameField = Field(
    min_length=3,
    max_length=64,
    pattern=r"^[A-Za-z0-9._@\-]+$",
    description="英数字と . _ @ - のみ",
)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    role: Role
    is_active: bool
    is_system_admin: bool
    mfa_enabled: bool
    # **キー自体は含めない。** 書き込み専用（パスワードと同じ扱い）。登録済み
    # かどうかだけをアカウント設定画面・ユーザー管理画面に見せる。ORM の
    # `routing_api_key_encrypted` とは名前が違うため自動では埋まらず、
    # 呼び出し側（router）が `model_validate` の後に明示的にセットする
    # （`ProjectRead.permissions` 等、他の「計算して足す」フィールドと同じ型）
    routing_api_key_configured: bool = False
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int
    # **表示専用。** 権限判定には使わない（`role` とは別軸のまま）。
    # `role` がグローバルでは "viewer" でも、自分の Project では owner
    # （オンラインサインアップの既定）ということがあり、一覧でそれが
    # 分かるようにするため（`app/api/routers/users.py::list_users` が埋める）。
    is_project_owner: bool = False


def user_read(user: Any) -> UserRead:
    """`UserRead.model_validate` + ORM 専用の計算フィールドを埋める。

    `routing_api_key_configured` は ORM 側の列名（`routing_api_key_encrypted`）
    と違うため自動では埋まらない。呼び出し側で個別に書くと足し忘れが起きる
    （`is_project_owner` は一覧専用の別経路で埋めるため、ここでは触らない）。
    """
    read = UserRead.model_validate(user)
    read.routing_api_key_configured = user.routing_api_key_encrypted is not None
    return read


class UserCreate(BaseModel):
    username: str = UsernameField
    email: EmailStr
    password: str = Field(min_length=1, description="長さの検査はサーバ設定に従う")
    role: Role = "viewer"


class UserUpdate(BaseModel):
    version: int = Field(description="楽観的ロック用。取得時の version を送る")
    email: EmailStr | None = None
    role: Role | None = None
    is_active: bool | None = None
    is_system_admin: bool | None = Field(
        default=None,
        description=(
            "システム管理者フラグ。ユーザー管理・Project の管理・メンバー管理ができる。"
            "Project のデータ本体へのアクセスには別途 Project のメンバー登録が必要"
        ),
    )


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=1)


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_agent: str | None
    # INET 列は文字列として返す
    ip_address: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime


class RevokedSessions(BaseModel):
    revoked: int
