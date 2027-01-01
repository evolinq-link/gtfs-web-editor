"""料金プラン(free/basic)を Project に追加する

`projects.plan` を追加する。役割(owner/editor/viewer)とは独立の軸で、
その Project でどの機能が有効かを決める(`app/security/plan_features.py`)。

**既存 Project は全て basic にする。** 導入時点で使えていた機能(住民向け
時刻表・Shape Editor の経路探索)を既存事業者から取り上げないため
(`server_default='basic'` で追加 → 直後に既定値だけ free へ変更、という
2 段構えにすると、既存行は一括 basic・以降の新規 Project は free になる)。
`0012_user_system_admin_flag.py` と同じパターン。

Revision ID: 0015
Revises: 0014
Create Date: 2026-08-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # server_default='basic' で追加すると、既存行はこの時点で一括 basic になる。
    op.add_column(
        "projects",
        sa.Column("plan", sa.String(length=16), nullable=False, server_default=sa.text("'basic'")),
    )
    # 以降の新規行は free を既定にする。
    op.alter_column("projects", "plan", server_default=sa.text("'free'"))
    op.create_check_constraint("plan_valid", "projects", "plan IN ('free', 'basic')")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_projects_plan_valid"), "projects", type_="check")
    op.drop_column("projects", "plan")
