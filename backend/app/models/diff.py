"""差分（Diff）の記録（設計書 E-8 / 要件25）。

**編集を持ち運べる形にする。** ダイヤ改正の前後で同じ修正を 2 度入れる作業を
無くすため、編集を差分として取り出し、別 Dataset へ適用できるようにする。

`record_key` を**内部 pk ではなく GTFS の自然キー**で持つのが要点である。
Diff は別 Dataset・別インスタンスへ渡りうるので、内部 pk では意味を持たない。
適用時に自然キーから pk を解決し、解決できなければその entry を失敗として残す。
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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

DIFF_STATUSES = ("open", "exported", "applied", "failed")
DIFF_OPERATIONS = ("INSERT", "UPDATE", "DELETE")


class DiffSet(Base):
    __tablename__ = "diff_sets"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 由来の Dataset。**消えても差分は残す**（別 Dataset へ適用できる形なので、
    # 元が無くなっても価値がある）
    source_dataset_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True
    )
    # 作られた時点の内容の指紋。適用先が別物だと警告する材料
    base_dataset_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default=text("'open'")
    )
    entry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    format_version: Mapped[str] = mapped_column(
        Text, nullable=False, default="1.0", server_default=text("'1.0'")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    entries: Mapped[list[DiffEntry]] = relationship(
        back_populates="diff_set", cascade="all, delete-orphan", order_by="DiffEntry.seq"
    )

    __table_args__ = (CheckConstraint(f"status IN {DIFF_STATUSES}", name="status_valid"),)

    def __repr__(self) -> str:
        return f"<DiffSet id={self.id} name={self.name!r} entries={self.entry_count}>"


class DiffEntry(Base):
    __tablename__ = "diff_entries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    diff_set_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("diff_sets.id", ondelete="CASCADE"), nullable=False
    )
    # 適用順。**順序に意味がある**（親を作ってから子を作る）
    seq: Mapped[int] = mapped_column(Integer, nullable=False)

    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(String(10), nullable=False)
    record_key: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    apply_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    diff_set: Mapped[DiffSet] = relationship(back_populates="entries")

    __table_args__ = (
        CheckConstraint(f"operation IN {DIFF_OPERATIONS}", name="operation_valid"),
        UniqueConstraint("diff_set_id", "seq", name="uq_diff_entries_diff_set_id_seq"),
        Index("ix_diff_entries_table", "diff_set_id", "table_name"),
    )

    def __repr__(self) -> str:
        return f"<DiffEntry seq={self.seq} {self.operation} {self.table_name}>"
