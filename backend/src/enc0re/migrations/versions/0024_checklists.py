"""Add collaborative checklists."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "checklist",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("owner_id", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("visibility", sa.String(10), nullable=False, server_default="private"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("visibility IN ('group', 'private')", name="visibility"),
    )
    op.create_table(
        "checklist_item",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "checklist_id",
            sa.BigInteger(),
            sa.ForeignKey("checklist.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("note", sa.String(1000), nullable=False, server_default=""),
        sa.Column("done", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_index("ix_checklist_item_checklist_id", "checklist_item", ["checklist_id"])
    op.create_table(
        "checklist_member",
        sa.Column(
            "checklist_id",
            sa.BigInteger(),
            sa.ForeignKey("checklist.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("can_edit", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_index("ix_checklist_member_user_id", "checklist_member", ["user_id"])


def downgrade():
    op.drop_table("checklist_member")
    op.drop_table("checklist_item")
    op.drop_table("checklist")
