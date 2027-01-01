"""事業者の cEMV を公式仕様の列として扱う。

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agency", sa.Column("cemv_support", sa.SmallInteger(), nullable=True))
    # 以前は未知列として保持していた値。路線の NULL には推測値を補わない。
    op.execute(
        """
        UPDATE agency
        SET cemv_support = (extra_fields ->> 'cemv_support')::smallint,
            extra_fields = extra_fields - 'cemv_support'
        WHERE extra_fields ->> 'cemv_support' IN ('0', '1', '2')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE agency
        SET extra_fields = jsonb_set(extra_fields, '{cemv_support}', to_jsonb(cemv_support::text))
        WHERE cemv_support IS NOT NULL
        """
    )
    op.drop_column("agency", "cemv_support")
