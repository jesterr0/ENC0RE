"""Custom qualifier values: cuts members type in when claiming.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06 18:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "custom_qualifier_value",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("qualifier_key", sa.String(32), nullable=False),
        sa.Column("value_key", sa.String(32), nullable=False),
        sa.Column("label", sa.String(40), nullable=False),
        sa.Column("aliases", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_by_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.UniqueConstraint("qualifier_key", "value_key"),
    )


def downgrade() -> None:
    op.drop_table("custom_qualifier_value")
