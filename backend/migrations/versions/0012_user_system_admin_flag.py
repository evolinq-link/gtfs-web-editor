"""既存ユーザーをシステム管理者化する（複数事業者対応の移行安全策）

`users.is_system_admin` を追加する。`role`（グローバルに何ができるか）とは
独立の軸で、「Project の所属チェックを免除されるか（全事業者を横断できる
か）」を表す。

**既存ユーザーは全員 true にする。** 移行日に誰も締め出さないため
（`server_default=true` で追加 → 直後に既定値だけ false へ変更、という
2 段構えにすると、既存行は一括 true・以降の新規行は false になる）。

`role='admin'` は `is_system_admin=true` を伴わなければならない
（CHECK 制約）。Project に閉じたユーザーが誤ってグローバル `role='admin'`
を持ち、`MANAGE_USERS` 等をすり抜けることを防ぐ。逆方向は強制しない —
`is_system_admin=true` かつ `role='viewer'`（全事業者を閲覧できるが編集は
しない監査担当）は正当な組み合わせであるため。

Revision ID: 0012
Revises: 0011
Create Date: 2026-08-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # server_default=true で追加すると、既存行はこの時点で一括 true になる。
    op.add_column(
        "users",
        sa.Column(
            "is_system_admin", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )
    # 以降の新規行は false を既定にする（新規ユーザーは Project 単位のみ）。
    op.alter_column("users", "is_system_admin", server_default=sa.text("false"))
    op.create_check_constraint(
        "system_admin_role_consistency", "users", "role != 'admin' OR is_system_admin = true"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_users_system_admin_role_consistency"), "users", type_="check")
    op.drop_column("users", "is_system_admin")
