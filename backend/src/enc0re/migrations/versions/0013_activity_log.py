"""Manager activity log (docs/scope/activity-log.md, gap G14).

Revision ID: 0013
Revises: 0011
Create Date: 2026-12-04 10:00:00

Not 0012: migrate.SQUASHED restamps a database at "0012" (the old
development head) to 0001, so that revision ID is never used.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "activity_entry",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_name", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("target_type", sa.String(length=24), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=True),
        sa.Column("target_label", sa.Text(), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["app_user.id"],
            name=op.f("fk_activity_entry_actor_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_entry")),
    )
    op.create_index("ix_activity_entry_at", "activity_entry", ["at"])
    op.create_index(
        "ix_activity_entry_target", "activity_entry", ["target_type", "target_id", "at"]
    )
    op.create_index("ix_activity_entry_actor", "activity_entry", ["actor_id", "at"])


def downgrade() -> None:
    op.drop_index("ix_activity_entry_actor", table_name="activity_entry")
    op.drop_index("ix_activity_entry_target", table_name="activity_entry")
    op.drop_index("ix_activity_entry_at", table_name="activity_entry")
    op.drop_table("activity_entry")
