"""users への routing_api_key_encrypted 追加。

経路探索エンジン(GraphHopper)のAPIキーを、システム全体の設定から
利用者ごとの設定へ変更する（1つの鍵を全テナントで共有すると、無料枠・
レート制限を奪い合うため）。MFAシークレットと同じく可逆暗号化(Fernet)で
保存する（`app/security/routing_key.py`）。

Revision ID: 0023
Revises: 0022
Create Date: 2026-08-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("routing_api_key_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "routing_api_key_encrypted")
