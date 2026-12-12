"""Personal API tokens get a scope: read (all existing tokens) or write.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing tokens stay read-only.
    op.add_column(
        "api_token",
        sa.Column("scope", sa.String(length=8), server_default="read", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("api_token", "scope")
