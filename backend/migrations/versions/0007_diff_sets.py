"""差分（Diff）の記録（設計書 E-8 / 要件25）

編集を差分として取り出し、**同一フィードの別 Dataset へ適用**できるようにする。
ダイヤ改正の前後で同じ修正を 2 度入れる作業を無くすためである。

要点:
  - `record_key` は**GTFS の自然キー**。内部 pk では別 Dataset へ適用できない
  - `before_data` / `after_data` は監査ログのスナップショットをそのまま持つ
  - 適用の成否は entry ごとに残す（`applied_at` / `apply_error`）

Revision ID: 0007
Revises: 0006
Create Date: 2026-08-12

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "diff_sets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_dataset_id", sa.BigInteger(), nullable=True),
        sa.Column("base_dataset_sha256", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'open'")),
        sa.Column("entry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("format_version", sa.Text(), nullable=False, server_default=sa.text("'1.0'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'exported', 'applied', 'failed')",
            name=op.f("ck_diff_sets_status_valid"),
        ),
        sa.ForeignKeyConstraint(["source_dataset_id"], ["datasets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "diff_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("diff_set_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("operation", sa.String(length=10), nullable=False),
        sa.Column("record_key", postgresql.JSONB(), nullable=False),
        sa.Column("before_data", postgresql.JSONB(), nullable=True),
        sa.Column("after_data", postgresql.JSONB(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("apply_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "operation IN ('INSERT', 'UPDATE', 'DELETE')",
            name=op.f("ck_diff_entries_operation_valid"),
        ),
        sa.ForeignKeyConstraint(["diff_set_id"], ["diff_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("diff_set_id", "seq", name=op.f("uq_diff_entries_diff_set_id_seq")),
    )
    op.create_index("ix_diff_entries_table", "diff_entries", ["diff_set_id", "table_name"])


def downgrade() -> None:
    op.drop_index("ix_diff_entries_table", table_name="diff_entries")
    op.drop_table("diff_entries")
    op.drop_table("diff_sets")
