"""variant profiles

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01 18:23:32.926308
"""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

V1 = {
    "attributes": [
        {
            "key": "res",
            "label": "Resolution",
            "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
            "default": None,
        }
    ],
    "variants": [{"res": "1080p"}, {"res": "2160p"}],
}


def upgrade() -> None:
    op.create_table(
        "variant_profile",
        sa.Column("version", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_variant_profile_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("version", name=op.f("pk_variant_profile")),
    )
    # Version 1 reproduces the keys milestone 1 used (res=1080p, res=2160p), so
    # existing claims and releases stay valid. Written literally: migrations must
    # not depend on application code that may change later.
    op.execute(
        sa.text(
            "INSERT INTO variant_profile (version, definition) VALUES (1, CAST(:d AS jsonb))"
        ).bindparams(d=json.dumps(V1))
    )
    # Replaced by variant_profile.
    op.execute("DELETE FROM instance_setting WHERE key = 'variants'")


def downgrade() -> None:
    op.drop_table("variant_profile")
