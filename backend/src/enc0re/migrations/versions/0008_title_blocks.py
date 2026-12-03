"""Blocked titles (docs/scope/blocked-titles.md).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03 23:30:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "title_block",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("blocked_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "blocked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("media_type IN ('movie', 'tv')", name=op.f("ck_title_block_media_type")),
        sa.CheckConstraint(
            "season_number IS NULL OR media_type = 'tv'",
            name=op.f("ck_title_block_season_only_for_tv"),
        ),
        sa.ForeignKeyConstraint(
            ["blocked_by"],
            ["app_user.id"],
            name=op.f("fk_title_block_blocked_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_title_block")),
    )
    op.create_index(
        "uq_title_block_work",
        "title_block",
        ["media_type", "tmdb_id", sa.text("coalesce(season_number, -1)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_title_block_work", table_name="title_block")
    op.drop_table("title_block")
