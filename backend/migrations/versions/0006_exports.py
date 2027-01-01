"""Export の成果物（設計書 G-3 / API 設計 5-3）

出力した ZIP を履歴として残す。**その場で作って渡すだけにしない**理由:

  - 提出したものと同じファイルを後から取り出せる必要がある（sha256 で同一性を示す）
  - 大きなフィードでは作成に時間がかかる（将来 Job にする / G-3）
  - 「いつ・誰が・どの版で出したか」を監査ログと突き合わせられる

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-12

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exports",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("target_spec", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default=sa.text("'ready'")),
        sa.Column("filename", sa.Text(), nullable=False),
        # 成果物を消しても履歴は残す（何を出したかの記録に価値がある）
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("file_counts", sa.dialects.postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("passthrough_files", sa.dialects.postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("validation_run_id", sa.BigInteger(), nullable=True),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "target_spec IN ('gtfs_jp_4', 'gtfs_jp_3', 'as_imported')",
            name=op.f("ck_exports_target_spec_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'ready', 'failed', 'deleted')",
            name=op.f("ck_exports_status_valid"),
        ),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["validation_run_id"], ["validation_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exports_dataset_id_created_at", "exports", ["dataset_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_exports_dataset_id_created_at", table_name="exports")
    op.drop_table("exports")
