"""事業者情報（Project 単位の入力の種）

設計書 E-10。同じ事業者名・URL・法人番号を 1 つのフィードの中で最大 4 回
（agency / feed_info / attributions / jp_agency_info）打つことになり、ダイヤ改正で
Dataset を作り直せばまた同じ回数打つ。Project に 1 度入れておき、新規行の初期値
として出すための表である。

要点:
  - `project_id` を主キーにして 1:0..1 を強制する（jp_agency_info と同じ手口）
  - Project を消せば一緒に消える（CASCADE）。フィードのデータではなく
    入力の補助なので、残す意味がない
  - **フィードのデータと繋がない。** ここを直しても既存の Dataset は変わらない
    （種であって参照ではない）

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-11

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "project_agency_profiles",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        # agency.txt へ入る値
        sa.Column("agency_id", sa.Text(), nullable=True),
        sa.Column("agency_name", sa.Text(), nullable=True),
        sa.Column("agency_url", sa.Text(), nullable=True),
        sa.Column("agency_phone", sa.Text(), nullable=True),
        sa.Column("agency_email", sa.Text(), nullable=True),
        sa.Column("agency_fare_url", sa.Text(), nullable=True),
        # feed_info.txt へ入る値（空なら事業者の値を使う）
        sa.Column("publisher_name", sa.Text(), nullable=True),
        sa.Column("publisher_url", sa.Text(), nullable=True),
        # agency_jp.txt（旧版）へ入る値
        sa.Column("official_name", sa.Text(), nullable=True),
        sa.Column("zip_number", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("president_pos", sa.Text(), nullable=True),
        sa.Column("president_name", sa.Text(), nullable=True),
        # 共通列（TimestampMixin / VersionMixin / ActorMixin）
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("project_id"),
    )


def downgrade() -> None:
    op.drop_table("project_agency_profiles")
