"""audit_logs に project_id での索引を追加（複数事業者対応 / 設計書 E-11）

`GET /api/projects/{project_id}/audit-log` が主要なアクセスパターンとして
`WHERE project_id = :x ORDER BY created_at DESC` を打つ。既存の索引は
dataset_id/user_id/created_at 単体のみで project_id を含まないため、
このエンドポイント追加に合わせて複合索引を足す。

Revision ID: 0014
Revises: 0013
Create Date: 2026-08-15

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_audit_logs_project_id_created_at"),
        "audit_logs",
        ["project_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_audit_logs_project_id_created_at"), table_name="audit_logs")
