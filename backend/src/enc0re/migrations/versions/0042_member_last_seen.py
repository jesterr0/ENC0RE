"""When a member last used the site or an API token.

Revision ID: 0042
Revises: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
    # Start from the best record there is: live sessions, API token use and the
    # last sign-in. Ended sessions are gone, so this can be earlier than the truth.
    op.execute(
        """
        UPDATE app_user u SET last_seen_at = (
            SELECT max(t) FROM (
                SELECT u.last_login_at AS t
                UNION ALL
                SELECT max(s.last_seen_at) FROM user_session s WHERE s.user_id = u.id
                UNION ALL
                SELECT max(a.last_used_at) FROM api_token a WHERE a.user_id = u.id
            ) seen
        )
        """
    )


def downgrade() -> None:
    op.drop_column("app_user", "last_seen_at")
