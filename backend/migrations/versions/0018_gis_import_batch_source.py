"""gis_import_batches に source(upload/api)を追加する

不動産情報ライブラリからの自動取得(実装計画「不動産情報ライブラリからの
GISレイヤ自動取得」参照)を、既存のShapefileアップロードと同じ
`gis_import_batches`/`gis_features` に記録できるようにする。既存行は
すべてアップロード経由なので `server_default='upload'` で追加する
（`0015_project_plan.py` と同じパターン）。

Revision ID: 0018
Revises: 0017
Create Date: 2026-08-16

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "gis_import_batches",
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default=sa.text("'upload'")
        ),
    )
    op.create_check_constraint(
        "source_valid", "gis_import_batches", "source IN ('upload', 'api')"
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_gis_import_batches_source_valid"), "gis_import_batches", type_="check"
    )
    op.drop_column("gis_import_batches", "source")
