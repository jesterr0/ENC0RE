"""Checklist descriptions can be up to 2000 characters.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "checklist",
        "description",
        existing_type=sa.String(500),
        type_=sa.String(2000),
        existing_nullable=False,
        existing_server_default="",
    )


def downgrade() -> None:
    op.alter_column(
        "checklist",
        "description",
        existing_type=sa.String(2000),
        type_=sa.String(500),
        existing_nullable=False,
        existing_server_default="",
    )
