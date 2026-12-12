"""Contribution adjustments can carry a category (bonus, correction, carry-over, other).

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contribution_entry", sa.Column("category", sa.String(16), nullable=True))
    op.create_check_constraint(
        op.f("ck_contribution_entry_category"),
        "contribution_entry",
        "category IS NULL OR (kind = 'adjustment'"
        " AND category IN ('bonus', 'correction', 'carry_over', 'other'))",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_contribution_entry_category"), "contribution_entry", type_="check")
    op.drop_column("contribution_entry", "category")
