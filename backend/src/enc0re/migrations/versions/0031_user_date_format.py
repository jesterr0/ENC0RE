"""Save each member's preferred display date format."""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("date_format", sa.String(3), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "date_format")
