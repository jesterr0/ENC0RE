"""Consumer subscriptions: which event types each consumer receives (contract 1.1).

Existing consumers keep receiving `claim.completed` from when they were first
seen, so their streams are unchanged.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03 20:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "consumer_subscription",
        sa.Column("consumer", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["consumer"],
            ["consumer.name"],
            name=op.f("fk_consumer_subscription_consumer_consumer"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("consumer", "event_type", name=op.f("pk_consumer_subscription")),
    )
    op.execute(
        "INSERT INTO consumer_subscription (consumer, event_type, first_seen_at) "
        "SELECT name, 'claim.completed', first_seen_at FROM consumer"
    )


def downgrade() -> None:
    op.drop_table("consumer_subscription")
