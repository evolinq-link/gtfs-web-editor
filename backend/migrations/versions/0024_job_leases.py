"""Fence expired workers and track recovery."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("execution_token", sa.String(32), nullable=True))
    op.add_column("jobs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "jobs",
        sa.Column("recovery_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Deploy with workers drained. Legacy running rows have no owner and must be recovered.
    op.execute("UPDATE jobs SET lease_expires_at = now() WHERE status = 'running'")


def downgrade() -> None:
    for name in ("recovery_pending", "lease_expires_at", "heartbeat_at", "execution_token"):
        op.drop_column("jobs", name)
