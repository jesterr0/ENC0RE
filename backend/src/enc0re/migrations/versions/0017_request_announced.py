"""When a request's current opening was announced (request.opened, gap G9).

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-05 14:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tracker_request",
        sa.Column("opened_announced_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_column("tracker_request", "opened_announced_at")
