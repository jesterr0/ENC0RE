"""Tracker requests (docs/scope/request-sources.md, gap G9).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-05 02:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tracker_request",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "source_id",
            sa.BigInteger(),
            sa.ForeignKey("release_source.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_item_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("url", sa.String(2048)),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("claimed_on_tracker", sa.Boolean()),
        sa.Column("reward_amount", sa.Numeric(20, 2)),
        sa.Column("reward_unit", sa.String(16)),
        sa.Column(
            "evidence",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "external_ids",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("opened_at", sa.DateTime(timezone=True)),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.Column("match_status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("match_reason", sa.String(64)),
        sa.Column("match_detail", sa.Text()),
        sa.Column("parsed", postgresql.JSONB()),
        sa.Column("matched_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("media_type", sa.String(8)),
        sa.Column("tmdb_id", sa.BigInteger()),
        sa.Column("season_number", sa.Integer()),
        sa.Column("episode_number", sa.Integer()),
        sa.Column("variant_key", sa.String(255)),
        sa.Column("title_set", postgresql.JSONB()),
        sa.Column(
            "title_set_by", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")
        ),
        sa.Column("dismissed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "dismissed_by", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL")
        ),
        sa.Column(
            "fulfilled_release_id",
            sa.BigInteger(),
            sa.ForeignKey("release.id", ondelete="SET NULL"),
        ),
        sa.Column("fulfilled_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("source_id", "source_item_id"),
        sa.CheckConstraint("status IN ('open', 'pending', 'filled')", name="status"),
        sa.CheckConstraint(
            "match_status IN ('pending', 'matched', 'unresolved', 'dismissed')",
            name="match_status",
        ),
    )
    op.create_index(
        "ix_tracker_request_pending",
        "tracker_request",
        ["next_attempt_at", "id"],
        postgresql_where=sa.text("match_status = 'pending'"),
    )
    op.create_index(
        "ix_tracker_request_unit", "tracker_request", ["media_type", "tmdb_id", "season_number"]
    )
    op.create_index(
        "ix_tracker_request_live",
        "tracker_request",
        ["source_id", "id"],
        postgresql_where=sa.text("withdrawn_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("tracker_request")
