"""Queue manual requests for core worker tasks."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "worker_status", sa.Column("requests", JSONB, nullable=False, server_default="{}")
    )


def downgrade() -> None:
    op.drop_column("worker_status", "requests")
