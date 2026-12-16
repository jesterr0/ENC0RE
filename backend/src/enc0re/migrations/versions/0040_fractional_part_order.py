"""TMDB episode group parts can have a fractional order (108.5).

Revision ID: 0040
Revises: 0039
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "catalog_episode_group_part",
        "part_order",
        type_=sa.Double(),
        existing_type=sa.Integer(),
        existing_nullable=True,
    )


def downgrade() -> None:
    # The projection is rebuilt on every refresh, so rounding here loses nothing.
    op.alter_column(
        "catalog_episode_group_part",
        "part_order",
        type_=sa.Integer(),
        existing_type=sa.Double(),
        existing_nullable=True,
        postgresql_using="round(part_order)::integer",
    )
