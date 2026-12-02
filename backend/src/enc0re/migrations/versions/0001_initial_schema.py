"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-01 17:17:56.427810
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('manager', 'member')", name=op.f("ck_app_user_role")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_user")),
    )
    op.create_index(
        "uq_app_user_username_lower",
        "app_user",
        [sa.literal_column("lower(username)")],
        unique=True,
    )
    op.create_table(
        "catalog_genre",
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("media_type", "id", name=op.f("pk_catalog_genre")),
    )
    op.create_table(
        "catalog_season",
        sa.Column("series_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("air_date", sa.Date(), nullable=True),
        sa.Column("episode_count", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("series_id", "season_number", name=op.f("pk_catalog_season")),
    )
    op.create_table(
        "catalog_sync_state",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("title_count", sa.BigInteger(), nullable=True),
        sa.Column("season_count", sa.BigInteger(), nullable=True),
        sa.Column("duration_seconds", sa.Double(), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_catalog_sync_state_singleton")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_sync_state")),
    )
    op.create_table(
        "catalog_title",
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("original_title", sa.Text(), nullable=True),
        sa.Column("release_date", sa.Date(), nullable=True),
        sa.Column("original_language", sa.String(length=64), nullable=True),
        sa.Column("popularity", sa.Double(), nullable=True),
        sa.Column("vote_count", sa.BigInteger(), nullable=True),
        sa.Column("imdb_id", sa.String(length=16), nullable=True),
        sa.Column("poster_path", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("media_type", "tmdb_id", name=op.f("pk_catalog_title")),
    )
    op.create_index(
        "ix_catalog_title_browse",
        "catalog_title",
        ["media_type", sa.literal_column("popularity DESC NULLS LAST"), "tmdb_id"],
        unique=False,
    )
    op.create_table(
        "catalog_title_genre",
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("genre_id", sa.Integer(), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint(
            "media_type", "genre_id", "tmdb_id", name=op.f("pk_catalog_title_genre")
        ),
    )
    op.create_table(
        "release",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("variant_key", sa.String(length=255), nullable=False),
        sa.Column("title_snapshot", sa.Text(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("media_type IN ('movie', 'tv')", name=op.f("ck_release_media_type")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release")),
    )
    op.create_index(
        "ix_release_work",
        "release",
        ["media_type", "tmdb_id", sa.literal_column("coalesce(season_number, -1)"), "variant_key"],
        unique=False,
    )
    op.create_table(
        "claim",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("variant_key", sa.String(length=255), nullable=False),
        sa.Column("profile_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("title_snapshot", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_id", sa.BigInteger(), nullable=True),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(media_type = 'movie' AND season_number IS NULL) OR (media_type = 'tv' AND season_number IS NOT NULL)",
            name=op.f("ck_claim_scope"),
        ),
        sa.CheckConstraint("media_type IN ('movie', 'tv')", name=op.f("ck_claim_media_type")),
        sa.CheckConstraint(
            "state IN ('active', 'completed', 'canceled', 'expired')", name=op.f("ck_claim_state")
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_id"],
            ["app_user.id"],
            name=op.f("fk_claim_closed_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["app_user.id"],
            name=op.f("fk_claim_member_id_app_user"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claim")),
    )
    op.create_index(op.f("ix_claim_member_id"), "claim", ["member_id"], unique=False)
    op.create_index(
        "uq_claim_active_work",
        "claim",
        ["media_type", "tmdb_id", sa.literal_column("coalesce(season_number, -1)"), "variant_key"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_table(
        "instance_setting",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["app_user.id"],
            name=op.f("fk_instance_setting_updated_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_instance_setting")),
    )
    op.create_table(
        "user_session",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_user_session_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_session")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_session_token_hash")),
    )
    op.create_index(op.f("ix_user_session_user_id"), "user_session", ["user_id"], unique=False)
    op.execute("INSERT INTO catalog_sync_state (id) VALUES (1)")


def downgrade() -> None:
    op.drop_index(op.f("ix_user_session_user_id"), table_name="user_session")
    op.drop_table("user_session")
    op.drop_table("instance_setting")
    op.drop_index(
        "uq_claim_active_work", table_name="claim", postgresql_where=sa.text("state = 'active'")
    )
    op.drop_index(op.f("ix_claim_member_id"), table_name="claim")
    op.drop_table("claim")
    op.drop_index("ix_release_work", table_name="release")
    op.drop_table("release")
    op.drop_table("catalog_title_genre")
    op.drop_index("ix_catalog_title_browse", table_name="catalog_title")
    op.drop_table("catalog_title")
    op.drop_table("catalog_sync_state")
    op.drop_table("catalog_season")
    op.drop_table("catalog_genre")
    op.drop_index("uq_app_user_username_lower", table_name="app_user")
    op.drop_table("app_user")
