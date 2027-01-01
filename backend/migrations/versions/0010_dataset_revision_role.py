"""Dataset の改正ロール（現行 / 改正前 / 改正後）

`revision_role` を追加する。任意（NULL 許容）で、挙動には影響しない
表示専用のラベルである。同じ Project 内に複数の Dataset がある場合に、
どれが今の改正の前後かを一目で分けられるようにする（改正差分の比較先を
選ぶときの手がかりにもなる）。

Revision ID: 0010
Revises: 0009
Create Date: 2026-08-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("datasets", sa.Column("revision_role", sa.String(length=20), nullable=True))
    op.create_check_constraint(
        "revision_role_valid",
        "datasets",
        "revision_role IS NULL OR revision_role IN ('current', 'pre_revision', 'post_revision')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_datasets_revision_role_valid"), "datasets", type_="check")
    op.drop_column("datasets", "revision_role")
