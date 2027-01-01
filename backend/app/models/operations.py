"""運用系テーブル: Job / Audit Log / アプリ設定（設計書 E-6 / E-7 / E-9）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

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
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.user import User

# 設計書 B-5 の Job 種別
JOB_TYPES = (
    "IMPORT_ZIP",
    "IMPORT_URL",
    "IMPORT_REPOSITORY",
    "EXPORT",
    "VALIDATE",
    "APPLY_DIFF",
    "DATASET_DUPLICATE",
    "DATASET_DELETE",
    "RECALC_SHAPE_GEOM",
    "CASCADE_DELETE",
    "RT_POLL",
    "RT_REMATCH",
    "RT_PURGE",
    "IMPORT_GIS_LAYER",
)

JOB_STATUSES = ("queued", "running", "completed", "failed", "canceled")

# 設計書 E-7 の対象操作
AUDIT_ACTIONS = (
    "CREATE",
    "UPDATE",
    "DELETE",
    "IMPORT",
    "EXPORT",
    "COPY_TRIP",
    "TIME_SHIFT",
    "GENERATE_SHAPE",
    "APPLY_DIFF",
    "LOGIN",
    "PERMISSION_CHANGE",
)


class Job(Base):
    """Background Job の状態（要件37 / 設計書 E-6）。"""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default=text("'queued'")
    )

    dataset_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True
    )
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )

    # **秘密情報を入れない**（設計書 I-5）。認証情報は環境変数の参照名のみ。
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    progress: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    # 「stop_times を投入中 (823,000 / 1,284,022 行)」のような進行状況
    step: Mapped[str | None] = mapped_column(Text, nullable=True)

    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # **利用者向けの文言のみ。Stack Trace を入れない**（要件38）。
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    execution_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recovery_pending: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    celery_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 協調的キャンセルの要求フラグ（API 設計 8章）。
    # Worker が次のチェックポイントでこれを見て停止する。
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(f"type IN {JOB_TYPES}", name="type_valid"),
        CheckConstraint(f"status IN {JOB_STATUSES}", name="status_valid"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        Index("ix_jobs_dataset_id_queued_at", "dataset_id", "queued_at"),
        # 実行中・待機中のジョブだけを引く（一覧とバッジ表示で使う）
        Index(
            "ix_jobs_status_active",
            "status",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Job id={self.id} type={self.type} status={self.status}>"


class AuditLog(Base):
    """操作履歴（要件26 / 設計書 E-7）。

    **アプリ用 DB ロールに UPDATE / DELETE 権限を与えない**運用とする。
    ここには INSERT と SELECT しか行わない。書き込み API も提供しない
    （API 設計 11章）。
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)

    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # **CASCADE ではなく SET NULL。**
    # 「誰がいつ Dataset を削除したか」の記録が Dataset 削除で消えては
    # 監査の意味がない（設計書 E-7）。
    dataset_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    # 削除後も対象名が読めるようにする
    dataset_name_snapshot: Mapped[str | None] = mapped_column(String(255), nullable=True)

    action: Mapped[str] = mapped_column(String(24), nullable=False)

    entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    entity_gtfs_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 一覧では summary だけを返す。before/after は数百 KB になりうるため、
    # 詳細取得のときだけ読む（API 設計 11章）。
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    # アプリログとの突合（要件39）
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)

    # 表示用（API 応答では `user` として展開して返す）。FK は SET NULL なので、
    # ユーザー削除後は None になる（`user_id` 自体は残らない — 誰が操作したか
    # までは追えなくなるが、ログの行自体は消さない）。
    user: Mapped[User | None] = relationship(foreign_keys="AuditLog.user_id", viewonly=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(f"action IN {AUDIT_ACTIONS}", name="action_valid"),
        Index("ix_audit_logs_dataset_id_created_at", "dataset_id", "created_at"),
        Index("ix_audit_logs_project_id_created_at", "project_id", "created_at"),
        Index("ix_audit_logs_user_id_created_at", "user_id", "created_at"),
        Index("ix_audit_logs_entity_type_entity_id", "entity_type", "entity_id"),
        Index("ix_audit_logs_created_at", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<AuditLog id={self.id} action={self.action} user_id={self.user_id}>"


class AppSetting(Base):
    """実行時に変更できる設定（設計書 E-9）。

    `.env` を既定値、この表を実行時上書きとする 2 段構成。
    「ハードコードしない」（要件31）「設定可能にする」（要件40）に対応する。
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    updated_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"<AppSetting key={self.key!r}>"
