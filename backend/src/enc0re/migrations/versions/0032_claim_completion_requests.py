"""Store pending member requests to complete claims."""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("claim", sa.Column("completion_requested_at", sa.DateTime(timezone=True)))
    op.add_column("claim", sa.Column("completion_request_reason", sa.Text()))
    op.add_column("claim", sa.Column("completion_request_url", sa.Text()))


def downgrade() -> None:
    op.drop_column("claim", "completion_request_url")
    op.drop_column("claim", "completion_request_reason")
    op.drop_column("claim", "completion_requested_at")
