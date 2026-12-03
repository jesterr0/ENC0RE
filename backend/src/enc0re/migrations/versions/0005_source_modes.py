"""Source modes: trusted / review / observe replace the trusted flag.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04 10:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "release_source",
        sa.Column("mode", sa.String(length=16), server_default="review", nullable=False),
    )
    op.execute(
        "UPDATE release_source SET mode = CASE WHEN trusted THEN 'trusted' ELSE 'review' END"
    )
    op.create_check_constraint(
        op.f("ck_release_source_mode"),
        "release_source",
        "mode IN ('trusted', 'review', 'observe')",
    )
    op.drop_column("release_source", "trusted")


def downgrade() -> None:
    op.add_column(
        "release_source",
        sa.Column("trusted", sa.Boolean(), server_default="false", nullable=False),
    )
    # Observe has no equivalent: it becomes untrusted (review).
    op.execute("UPDATE release_source SET trusted = (mode = 'trusted')")
    op.drop_constraint(op.f("ck_release_source_mode"), "release_source", type_="check")
    op.drop_column("release_source", "mode")
