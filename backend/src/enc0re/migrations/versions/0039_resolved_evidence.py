"""A manager can resolve a sighting in review by naming its variant.

Revision ID: 0039
Revises: 0038
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sighting", sa.Column("resolved_evidence", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("sighting", "resolved_evidence")
