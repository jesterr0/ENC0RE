"""Add the inbox and suggestion removal requests."""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "inbox_notice",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "recipient_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("read_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_inbox_notice_recipient_created", "inbox_notice", ["recipient_id", "created_at", "id"]
    )
    op.create_table(
        "suggestion_removal_request",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column(
            "requested_by_id", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("decision", sa.String(10)),
        sa.Column(
            "reviewed_by_id", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "restored_by_id", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")
        ),
        sa.Column("restored_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("decision IN ('approved', 'dismissed')", name="decision"),
    )
    op.create_index(
        "uq_suggestion_removal_active",
        "suggestion_removal_request",
        ["tmdb_id"],
        unique=True,
        postgresql_where=sa.text(
            "decision IS NULL OR (decision = 'approved' AND restored_at IS NULL)"
        ),
    )


def downgrade():
    op.drop_table("suggestion_removal_request")
    op.drop_table("inbox_notice")
