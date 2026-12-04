"""Forum category "Announce" flag for forum.topic_published (gap G12).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04 04:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "forum_category",
        sa.Column("announce", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("forum_category", "announce")
