"""confirmed sightings

Sightings from untrusted sources now wait for a manager to confirm them before
they count as a release. Sightings matched before this keep their releases.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-02 16:56:42.062919
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sighting", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sighting", sa.Column("confirmed_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sighting_confirmed_by_app_user"),
        "sighting",
        "app_user",
        ["confirmed_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_sighting_confirmed_by_app_user"), "sighting", type_="foreignkey")
    op.drop_column("sighting", "confirmed_by")
    op.drop_column("sighting", "confirmed_at")
