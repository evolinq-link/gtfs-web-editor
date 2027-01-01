"""fare_table_sources を削除する（貼り付け取り込み機能を廃止したため）

**運賃表の貼り付け取り込みは Excel 出力・取り込みに置き換えた。** この表は
その下書き（グループ見出し＋金額の TSV）専用だったため、機能ごと不要になる。
`fare_rules` / `fare_attributes` / `stops.zone_id` には影響しない
（この表は画面の下書きで、GTFS には出していなかったため）。

Revision ID: 0011
Revises: 0010
Create Date: 2026-08-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("fare_table_sources")


def downgrade() -> None:
    op.create_table(
        "fare_table_sources",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("route_pk", sa.BigInteger(), nullable=False),
        sa.Column("unit", sa.Integer(), nullable=False, server_default=sa.text("10")),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("pk"),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["route_pk"], ["routes.pk"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("dataset_id", "route_pk", name=op.f("uq_fare_table_sources_route")),
    )
