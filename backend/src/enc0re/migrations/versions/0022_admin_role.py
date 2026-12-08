"""Add the Admin role and close outstanding privileged legacy links."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_app_user_role"), "app_user", type_="check")
    op.create_check_constraint(
        op.f("ck_app_user_role"), "app_user", "role IN ('admin', 'manager', 'member')"
    )
    op.execute(
        sa.text(
            "UPDATE access_link SET revoked_at = now() "
            "WHERE used_at IS NULL AND revoked_at IS NULL AND expires_at > now() "
            "AND (role = 'manager' OR kind = 'password_reset')"
        )
    )


def downgrade():
    op.execute(sa.text("UPDATE app_user SET role = 'manager' WHERE role = 'admin'"))
    op.drop_constraint(op.f("ck_app_user_role"), "app_user", type_="check")
    op.create_check_constraint(
        op.f("ck_app_user_role"), "app_user", "role IN ('manager', 'member')"
    )
