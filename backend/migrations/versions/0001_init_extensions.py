"""PostgreSQL 拡張の有効化

Revision ID: 0001
Revises:
Create Date: 2026-08-09

このマイグレーションはテーブルを作らない。以降のマイグレーションが前提とする
拡張を用意するだけである。

- postgis   … stops.geom / shapes.geom と空間検索（設計書 D-5・D-8）
- pg_trgm   … stop_name の部分一致検索用 GIN インデックス（設計書 D-5）
- btree_gin … 将来 JSONB と scalar の複合インデックスが必要になった場合の備え

postgis/postgis イメージは初期化時に既定 DB へ postgis を作るが、マネージド
PostgreSQL や既存 DB へ載せる場合は自前で作る必要がある。冪等に書いておく。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXTENSIONS = ("postgis", "pg_trgm", "btree_gin")


def upgrade() -> None:
    for extension in EXTENSIONS:
        op.execute(f'CREATE EXTENSION IF NOT EXISTS "{extension}"')


def downgrade() -> None:
    # 拡張は落とさない。同じ DB を他のスキーマが使っている場合に壊すため。
    # また postgis を DROP すると geometry 型の列定義ごと失われる。
    pass
