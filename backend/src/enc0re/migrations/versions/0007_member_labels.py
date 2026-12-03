"""Member labels and their assignments (docs/scope/member-labels.md).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03 22:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_label",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("slug", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("color", sa.String(length=7), nullable=False),
        sa.Column("icon", sa.String(length=32), nullable=True),
        sa.Column("colors_name", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("visible", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("min_points", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("exempt", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("color ~ '^#[0-9a-f]{6}$'", name=op.f("ck_member_label_color")),
        sa.CheckConstraint(
            "min_points IS NULL OR min_points >= 0", name=op.f("ck_member_label_min_points")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member_label")),
        sa.UniqueConstraint("slug", name=op.f("uq_member_label_slug")),
    )
    op.create_index(
        "uq_member_label_name_lower", "member_label", [sa.text("lower(name)")], unique=True
    )
    op.create_table(
        "member_label_assignment",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("label_id", sa.BigInteger(), nullable=False),
        sa.Column("assigned_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["app_user.id"],
            name=op.f("fk_member_label_assignment_assigned_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["label_id"],
            ["member_label.id"],
            name=op.f("fk_member_label_assignment_label_id_member_label"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_member_label_assignment_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "label_id", name=op.f("pk_member_label_assignment")),
    )
    op.create_index(
        op.f("ix_member_label_assignment_label_id"),
        "member_label_assignment",
        ["label_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_member_label_assignment_label_id"), table_name="member_label_assignment")
    op.drop_table("member_label_assignment")
    op.drop_index("uq_member_label_name_lower", table_name="member_label")
    op.drop_table("member_label")
