"""Validation の実行と指摘（設計書 E-5）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.dataset import Dataset

# `diff_apply` は差分を**適用した後**の検査（要件25）
VALIDATION_TRIGGERS = ("import", "manual", "pre_export", "pre_diff_apply", "diff_apply")
SEVERITIES = ("ERROR", "WARNING", "INFO")


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )

    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    # 適用したプロファイル。版が混在するため、いつどの基準で検査したかを
    # 残さないと結果を解釈できない（設計書 A-5-6）。
    profile: Mapped[str] = mapped_column(String(20), nullable=False)
    # ルールセットの版。過去の結果を後から解釈するために必要。
    validator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    # 将来の外部 Validator（MobilityData 等）連携用（要件12）
    external_validator: Mapped[str | None] = mapped_column(String(64), nullable=True)

    job_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    error_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    warning_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    info_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    # 保存上限に達した code の一覧（設計書 E-5）。
    # 「214 件と表示しているものが実は打ち切られている」を隠さないために必要。
    truncated_codes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )

    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    dataset: Mapped[Dataset] = relationship(foreign_keys=[dataset_id])
    issues: Mapped[list[ValidationIssue]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint(f"trigger IN {VALIDATION_TRIGGERS}", name="trigger_valid"),
        Index("ix_validation_runs_dataset_id_started_at", "dataset_id", "started_at"),
    )

    def __repr__(self) -> str:
        return (
            f"<ValidationRun id={self.id} dataset_id={self.dataset_id} errors={self.error_count}>"
        )


class ValidationIssue(Base):
    __tablename__ = "validation_issues"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("validation_runs.id", ondelete="CASCADE"), nullable=False
    )
    # run 経由でも辿れるが、Dataset 単位の集計を 1 テーブルで済ませるため持つ。
    dataset_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )

    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)

    # --- 該当エンティティ（要件42 の遷移を支える）-----------------------------
    # **`entity_pk` を持つことが要点である。** GTFS の文字列 ID だけでは、
    # ID が重複した壊れたフィードで行を特定できない。
    entity_table: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_pk: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    entity_gtfs_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Import 由来の指摘では、元ファイルの位置を残す
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    column_name: Mapped[str | None] = mapped_column(String(64), nullable=True)

    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    run: Mapped[ValidationRun] = relationship(back_populates="issues")

    __table_args__ = (
        CheckConstraint(f"severity IN {SEVERITIES}", name="severity_valid"),
        Index("ix_validation_issues_run_id_severity", "run_id", "severity"),
        Index("ix_validation_issues_run_id_code", "run_id", "code"),
        # Validation 一覧から該当行へ遷移するための引き
        Index(
            "ix_validation_issues_entity",
            "dataset_id",
            "entity_table",
            "entity_pk",
            postgresql_where=text("entity_pk IS NOT NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<ValidationIssue {self.severity} {self.code}>"
