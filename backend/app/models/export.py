"""Export の成果物（設計書 G-3 / E-12）。

**出力を履歴として残す。** 提出したものと同じファイルを後から取り出せること、
`sha256` で同一性を示せることが要る。成果物を削除しても行は残す（何を出したかの
記録に価値がある）ので `file_path` は NULL 可にしてある。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

TARGET_SPECS = ("gtfs_jp_4", "gtfs_jp_3", "as_imported", "international")
EXPORT_STATUSES = ("running", "ready", "failed", "deleted")


class Export(Base):
    __tablename__ = "exports"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )

    target_spec: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ready", server_default=text("'ready'")
    )

    filename: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # ファイルごとの行数。**出したものを説明できるようにする**
    file_counts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    passthrough_files: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )

    validation_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("validation_runs.id", ondelete="SET NULL"), nullable=True
    )
    error_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    job_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(f"target_spec IN {TARGET_SPECS}", name="target_spec_valid"),
        CheckConstraint(f"status IN {EXPORT_STATUSES}", name="status_valid"),
        # 履歴は Dataset ごとに新しい順で引く
        Index("ix_exports_dataset_id_created_at", "dataset_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<Export id={self.id} dataset_id={self.dataset_id} spec={self.target_spec}>"
