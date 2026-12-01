"""hidden suggestions

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01 18:48:02.164859
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hidden_suggestion",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("variant_key", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "media_type IN ('movie', 'tv')", name=op.f("ck_hidden_suggestion_media_type")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_hidden_suggestion_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hidden_suggestion")),
    )
    op.create_index(
        "uq_hidden_suggestion_work",
        "hidden_suggestion",
        [
            "user_id",
            "media_type",
            "tmdb_id",
            sa.literal_column("coalesce(season_number, -1)"),
            "variant_key",
        ],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_hidden_suggestion_work", table_name="hidden_suggestion")
    op.drop_table("hidden_suggestion")
