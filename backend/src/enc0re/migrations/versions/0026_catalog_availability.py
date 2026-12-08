"""Project movie and season readiness for Suggestions."""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalog_movie_availability",
        sa.Column("tmdb_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("digital_on", sa.Date()),
        sa.Column("physical_on", sa.Date()),
    )
    op.create_table(
        "catalog_season_availability",
        sa.Column("series_id", sa.BigInteger(), primary_key=True),
        sa.Column("season_number", sa.Integer(), primary_key=True),
        sa.Column("ready_on", sa.Date(), nullable=False),
        sa.Column("finale_known", sa.Boolean(), nullable=False),
    )
    op.execute(
        "UPDATE catalog_sync_state SET requested_at = now() WHERE last_success_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_table("catalog_season_availability")
    op.drop_table("catalog_movie_availability")
