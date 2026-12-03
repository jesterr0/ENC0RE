"""Contribution module: the points ledger and members' standings (decision 0004).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04 12:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contribution_standing",
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "since", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("notice_dismissed", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "status IN ('on_track', 'at_risk', 'below', 'new')",
            name=op.f("ck_contribution_standing_status"),
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["app_user.id"],
            name=op.f("fk_contribution_standing_member_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("member_id", name=op.f("pk_contribution_standing")),
    )
    op.create_table(
        "contribution_entry",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("claim_id", sa.BigInteger(), nullable=True),
        sa.Column("points", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("episodes", sa.Integer(), nullable=True),
        sa.Column("rule", sa.String(length=60), nullable=True),
        sa.Column("earned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'claim' AND claim_id IS NOT NULL) OR (kind = 'adjustment' AND claim_id IS NULL AND points IS NOT NULL)",
            name=op.f("ck_contribution_entry_kind_fields"),
        ),
        sa.CheckConstraint(
            "kind IN ('claim', 'adjustment')", name=op.f("ck_contribution_entry_kind")
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["app_user.id"],
            name=op.f("fk_contribution_entry_actor_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"], ["claim.id"], name=op.f("fk_contribution_entry_claim_id_claim")
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["app_user.id"],
            name=op.f("fk_contribution_entry_member_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contribution_entry")),
        sa.UniqueConstraint("claim_id", name=op.f("uq_contribution_entry_claim_id")),
    )
    op.create_index(
        "ix_contribution_entry_member_earned",
        "contribution_entry",
        ["member_id", "earned_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_contribution_entry_member_earned", table_name="contribution_entry")
    op.drop_table("contribution_entry")
    op.drop_table("contribution_standing")
