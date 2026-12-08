"""Core worker status."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_status",
        sa.Column("id", sa.SmallInteger, primary_key=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("last_pass_at", sa.DateTime(timezone=True)),
        sa.Column("tasks", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint("id = 1", name="singleton"),
    )


def downgrade():
    op.drop_table("worker_status")
