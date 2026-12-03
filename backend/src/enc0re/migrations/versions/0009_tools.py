"""Tools module (docs/scope/tools.md).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04 00:30:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _now(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        "tool",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("download_url", sa.String(length=500), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool")),
    )
    op.create_index("uq_tool_name_lower", "tool", [sa.text("lower(name)")], unique=True)

    op.create_table(
        "tool_release",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("tool_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("changelog", sa.Text(), nullable=False),
        sa.Column("important", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("announce", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=True),
        _now("created_at"),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("edited_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tool_id"], ["tool.id"], name=op.f("fk_tool_release_tool_id_tool"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["app_user.id"],
            name=op.f("fk_tool_release_author_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["edited_by"],
            ["app_user.id"],
            name=op.f("fk_tool_release_edited_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_release")),
        sa.UniqueConstraint("tool_id", "version", name=op.f("uq_tool_release_tool_id_version")),
    )
    op.create_index("ix_tool_release_tool_id_id", "tool_release", ["tool_id", "id"])

    op.create_table(
        "tool_ack",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("tool_id", sa.BigInteger(), nullable=False),
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        _now("acked_at"),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["app_user.id"],
            name=op.f("fk_tool_ack_member_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tool_id"], ["tool.id"], name=op.f("fk_tool_ack_tool_id_tool"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["tool_release.id"],
            name=op.f("fk_tool_ack_release_id_tool_release"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_ack")),
        sa.UniqueConstraint("member_id", "tool_id", name=op.f("uq_tool_ack_member_id_tool_id")),
    )
    op.create_index(op.f("ix_tool_ack_release_id"), "tool_ack", ["release_id"])


def downgrade() -> None:
    op.drop_table("tool_ack")
    op.drop_index("ix_tool_release_tool_id_id", table_name="tool_release")
    op.drop_table("tool_release")
    op.drop_index("uq_tool_name_lower", table_name="tool")
    op.drop_table("tool")
