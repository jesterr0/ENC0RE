"""Release source job state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "release_source",
        sa.Column("job_state", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
    )


def downgrade():
    op.drop_column("release_source", "job_state")
