"""Add optional member contact email."""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("app_user", sa.Column("email", sa.String(254), nullable=True))


def downgrade():
    op.drop_column("app_user", "email")
