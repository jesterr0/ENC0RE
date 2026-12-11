"""Store warnings and errors from Encore's own processes."""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "log_entry",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("repeat_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=False),
        sa.Column("component", sa.String(64), nullable=False),
        sa.Column(
            "source_id",
            sa.BigInteger(),
            sa.ForeignKey("release_source.id", ondelete="CASCADE"),
        ),
        sa.Column("logger", sa.String(128), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("traceback", sa.Text()),
    )
    op.create_index("ix_log_entry_at", "log_entry", [sa.text("at DESC")])
    op.create_index("ix_log_entry_level_at", "log_entry", ["level", sa.text("at DESC")])
    op.create_index("ix_log_entry_component_at", "log_entry", ["component", sa.text("at DESC")])


def downgrade() -> None:
    op.drop_table("log_entry")
