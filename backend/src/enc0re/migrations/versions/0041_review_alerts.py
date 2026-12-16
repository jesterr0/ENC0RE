"""Review alerts go out once per sighting and reason.

Revision ID: 0041
Revises: 0040
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sighting", sa.Column("review_alerted_reason", sa.String(length=64), nullable=True)
    )
    # What is in review now was reported when it arrived (or predates the
    # alerts): only what arrives from here on is news.
    op.execute(
        "UPDATE sighting SET review_alerted_reason = match_reason WHERE match_status = 'unresolved'"
    )


def downgrade() -> None:
    op.drop_column("sighting", "review_alerted_reason")
