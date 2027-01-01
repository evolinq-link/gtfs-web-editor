"""紙の運賃表の下書きを保存する（UI 設計 13-4）

**入力した表（グループ見出し＋金額）を路線ごとに保存し、いつでも同じ形で直せる
ようにする。** これが無いと、貼り付けて取り込んだ後に画面へ戻ると `fare_rules`
へ展開された組（最大で停留所数の 2 乗）しか残らず、事業者が持っている 14×14
（見出し＝停留所グループ）の運賃表として直せなくなる。もう一度 Excel から
貼り直すことになる。

**GTFS には出さない。** ここは画面の下書きであり、Export の対象にはしない
（`fare_rules` / `fare_attributes` / `stops.zone_id` が唯一の真実のまま）。

Revision ID: 0009
Revises: 0008
Create Date: 2026-08-14

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fare_table_sources",
        sa.Column("pk", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("route_pk", sa.BigInteger(), nullable=False),
        sa.Column("unit", sa.Integer(), nullable=False, server_default=sa.text("10")),
        # 貼り付けた TSV をそのまま持つ。展開前の見出し（グループ）を失わない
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
        # **路線ごとに 1 本だけ。** 同じ路線を 2 回貼ると上書きになる
        # （履歴を残す価値より、常に最新の下書きへ戻れることを優先する）
        sa.UniqueConstraint("dataset_id", "route_pk", name=op.f("uq_fare_table_sources_route")),
    )
    # **単独の索引は作らない。** (dataset_id, route_pk) の一意制約が dataset_id を
    # 先頭に持つため、dataset_id だけの絞り込みもそのまま使える


def downgrade() -> None:
    op.drop_table("fare_table_sources")
