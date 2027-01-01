"""ユーザーとセッション（設計書 E-1 / E-2）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.mixins import TimestampMixin, VersionMixin

if TYPE_CHECKING:
    from app.models.project import Project

ROLES = ("admin", "editor", "viewer")


class User(Base, TimestampMixin, VersionMixin):
    __tablename__ = "users"

    # SERIAL ではなく IDENTITY を使う（設計書 D-1）。標準 SQL であり、
    # ALWAYS にすることで pk を明示的に INSERT する経路を塞げる。
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    username: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)

    # enum 型ではなく CHECK 付き TEXT にする。PostgreSQL の enum は値の追加が
    # Migration で扱いにくく、将来 operator 等を足す余地を残したい（設計書 E-1）。
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="viewer", server_default=text("'viewer'")
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    # 複数事業者(Project)対応（設計書 E-11）。
    #
    # `role` とは独立の軸: `role` は「（システム管理者なら）グローバルに何が
    # できるか」、`is_system_admin` は「ユーザー管理・Project の管理・メンバー
    # 管理ができるか」を答える。Project のデータ本体（Dataset / GTFS / Job /
    # 差分 / 監査ログ等）へアクセスするには、システム管理者も含めて
    # `project_members` の所属行が必要。事業者に閉じたユーザーは
    # `project_members.role` だけで権限が決まり、`role` は既定の "viewer" の
    # まま。
    is_system_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_login_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # MFA(TOTP)。全員がオプションで有効化できる(必須化はしない)。
    # シークレットは可逆暗号化(Fernet)して保存する（`security/totp.py`）。
    # 平文やハッシュでは、ログインのたびに TOTP を計算し直すための
    # 復号ができない（パスワードや復旧コードと違い一方向ハッシュにできない）。
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 経路探索エンジン(GraphHopper)の API キー。利用者ごとの設定（1つの鍵を
    # 全テナントで共有すると、無料枠・レート制限を奪い合うため）。
    # MFAシークレットと同じ理由で可逆暗号化して保存する（`security/routing_key.py`）。
    routing_api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    projects: Mapped[list[Project]] = relationship(
        back_populates="creator",
        foreign_keys="Project.created_by",
        viewonly=True,
    )

    __table_args__ = (
        CheckConstraint(f"role IN {ROLES}", name="role_valid"),
        # `role='admin'`（グローバルに全権限）を持つなら、必ずシステム管理者
        # でなければならない。逆方向は強制しない —
        # `is_system_admin=true` かつ `role='viewer'`（所属 Project で閲覧だけ
        # できる監査担当）のような組み合わせは正当にありうるため。
        # ここを禁止すると、`MANAGE_USERS` 等（グローバル `role` だけで判定
        # する権限）を Project に閉じたユーザーがすり抜ける穴を防げなくなる。
        CheckConstraint(
            "role != 'admin' OR is_system_admin = true", name="system_admin_role_consistency"
        ),
        # 大文字小文字を区別しない一意性。"Admin" と "admin" の併存を防ぐ。
        Index("uq_users_username_lower", text("lower(username)"), unique=True),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} username={self.username!r} role={self.role}>"


class UserSession(Base):
    """Cookie セッションの実体（設計書 E-2）。

    Cookie の値そのものは保存しない。SHA-256 のみを持つため、DB が漏れても
    セッションを乗っ取れない。
    """

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # 延長の上限。スライディング延長を無限に繰り返せないようにする。
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="sessions")

    __table_args__ = (
        Index("ix_user_sessions_user_id", "user_id"),
        # 期限切れセッションの掃除で使う。生きているものだけを対象にする。
        Index(
            "ix_user_sessions_expires_at",
            "expires_at",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<UserSession id={self.id} user_id={self.user_id}>"


class PasswordResetToken(Base):
    """セルフサービス パスワードリセットの一時トークン。

    `UserSession` と同じ型: 平文は DB に保存せず SHA-256 のハッシュだけを持つ
    （`security/tokens.py` の `generate_token`/`hash_token` を流用）。トークンは
    256bit のランダム値であり低エントロピーな秘密ではないため、Argon2 等の
    遅いハッシュは不要（`tokens.py` の設計理由と同じ）。
    """

    __tablename__ = "password_reset_tokens"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # 使用済みマーク。1 回使ったら再利用できない（同じリンクを 2 回踏んでも
    # 2 回目はエラーにする）。
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_password_reset_tokens_user_id", "user_id"),
        # 期限切れ・使用済みトークンの掃除で使う。生きているものだけを対象にする。
        Index(
            "ix_password_reset_tokens_expires_at",
            "expires_at",
            postgresql_where=text("used_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<PasswordResetToken id={self.id} user_id={self.user_id}>"


class SignupRequest(Base):
    """オンラインサインアップの仮登録（本人確認前）。

    `PasswordResetToken` と同じ型（平文トークンは保存せずSHA-256のハッシュ
    のみを持つ）だが、この時点ではまだ `User` が存在しないため `user_id` の
    代わりにメールアドレス文字列そのものを持つ。確認が完了して初めて
    `User` / `Project` / `ProjectMember` を作る（`signup_service.confirm_signup`）。
    """

    __tablename__ = "signup_requests"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid()
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # 使用済みマーク。1 回使ったら再利用できない（`PasswordResetToken` と同じ）。
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # 大文字小文字を無視した既存トークンの突合・再送判定に使う。
        Index("ix_signup_requests_email", text("lower(email)")),
        # 期限切れ・使用済みトークンの掃除で使う。生きているものだけを対象にする。
        Index(
            "ix_signup_requests_expires_at",
            "expires_at",
            postgresql_where=text("used_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<SignupRequest id={self.id} email={self.email!r}>"


class MfaRecoveryCode(Base):
    """MFA復旧コード。認証アプリを紛失した場合に、TOTPの代わりに1回だけ使える。

    平文は発行時にしか見せない。DBにはSHA-256のハッシュだけを持つ
    （`security/tokens.py::hash_token` を流用。パスワードリセットの
    トークンと同じ理由でランダム値なので遅いハッシュは不要）。
    """

    __tablename__ = "mfa_recovery_codes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "ix_mfa_recovery_codes_user_id",
            "user_id",
            postgresql_where=text("used_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<MfaRecoveryCode id={self.id} user_id={self.user_id}>"


class MfaTrustedDevice(Base):
    """「この端末を記憶する」— 一定期間、ログインのMFAコード入力を省略する。

    `UserSession` と同じ型(トークンハッシュ + 有効期限 + 失効マーク)。
    Redisの一時チャレンジ(`mfa_challenge.py`)と異なり、こちらは数十日単位で
    生き続ける必要があるため Postgres に置く。
    """

    __tablename__ = "mfa_trusted_devices"

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "ix_mfa_trusted_devices_user_id",
            "user_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<MfaTrustedDevice id={self.id} user_id={self.user_id}>"
