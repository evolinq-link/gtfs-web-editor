"""datasets への expiry_warning_sent_for_date 追加。

feed_end_date の警告メール（`app/services/feed_expiry_service.py`）を
1つの有効期間につき1通に留めるための既送フラグ。値は「最後に警告した時点の
feed_end_date」そのものを持たせ、再取り込みで feed_end_date が変われば
自動的に未警告へ戻る（別途リセット処理を持たせる必要が無い）。

Revision ID: 0025
Revises: 0024
Create Date: 2026-10-01

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("datasets", sa.Column("expiry_warning_sent_for_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("datasets", "expiry_warning_sent_for_date")
