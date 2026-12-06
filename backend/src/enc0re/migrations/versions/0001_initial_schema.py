"""initial schema

The whole schema as of release 0.1.0, squashed from the development migrations
0001-0012 before anything was released. Later migrations only append.

Revision ID: 0001
Revises:
Create Date: 2026-12-02
"""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# The first variant profile (resolution only). Written literally: migrations
# must not depend on application code that may change later.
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
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("tagline", sa.Text(), nullable=True),
        sa.Column("vote_average", sa.Double(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=True),
        sa.Column("runtime", sa.Integer(), nullable=True),
        sa.Column("episode_count", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("media_type", "tmdb_id", name=op.f("pk_catalog_title")),
    )
    op.create_index(
        "ix_catalog_title_browse",
        "catalog_title",
        ["media_type", sa.literal_column("popularity DESC NULLS LAST"), "tmdb_id"],
        unique=False,
    )
    op.create_index("ix_catalog_title_imdb_id", "catalog_title", ["imdb_id"], unique=False)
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
        "consumer",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_consumer")),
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
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("name_key", sa.String(length=512), nullable=True),
        sa.Column("group_tag", sa.String(length=64), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("media_type IN ('movie', 'tv')", name=op.f("ck_release_media_type")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release")),
    )
    op.create_index(
        "ix_release_work",
        "release",
        ["media_type", "tmdb_id", sa.literal_column("coalesce(season_number, -1)"), "variant_key"],
        unique=False,
    )
    op.create_index("uq_release_name_key", "release", ["name_key"], unique=True)
    op.create_table(
        "theme",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column(
            "palette",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default='{"light": {}, "dark": {}}',
            nullable=False,
        ),
        sa.Column("css", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_theme")),
    )
    op.create_index("uq_theme_name_lower", "theme", [sa.literal_column("lower(name)")], unique=True)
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
        sa.Column("theme_id", sa.BigInteger(), nullable=True),
        sa.Column("builtin_theme", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("color_scheme", sa.String(length=8), nullable=True),
        sa.Column("avatar", sa.String(length=64), nullable=True),
        sa.Column("custom_css", sa.Text(), server_default="", nullable=False),
        sa.CheckConstraint(
            "color_scheme IN ('dark', 'light')", name=op.f("ck_app_user_color_scheme")
        ),
        sa.CheckConstraint("role IN ('manager', 'member')", name=op.f("ck_app_user_role")),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["theme.id"], name=op.f("fk_app_user_theme_id_theme"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_user")),
    )
    op.create_index(
        "uq_app_user_username_lower",
        "app_user",
        [sa.literal_column("lower(username)")],
        unique=True,
    )
    op.create_table(
        "access_link",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_id", sa.BigInteger(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'invite' AND role IN ('manager', 'member') AND user_id IS NULL) OR (kind = 'password_reset' AND role IS NULL AND user_id IS NOT NULL)",
            name=op.f("ck_access_link_target"),
        ),
        sa.CheckConstraint(
            "kind IN ('invite', 'password_reset')", name=op.f("ck_access_link_kind")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_access_link_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["used_by_id"],
            ["app_user.id"],
            name=op.f("fk_access_link_used_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_access_link_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_link")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_access_link_token_hash")),
    )
    op.create_index(op.f("ix_access_link_user_id"), "access_link", ["user_id"], unique=False)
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
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_id", sa.BigInteger(), nullable=True),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("completion_mode", sa.String(length=16), nullable=True),
        sa.Column("completed_release_id", sa.BigInteger(), nullable=True),
        sa.Column("completed_sighting_id", sa.BigInteger(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(media_type = 'movie' AND season_number IS NULL) OR (media_type = 'tv' AND season_number IS NOT NULL)",
            name=op.f("ck_claim_scope"),
        ),
        sa.CheckConstraint(
            "completion_mode IS NULL OR completion_mode IN ('automatic', 'manual')",
            name=op.f("ck_claim_completion_mode"),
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
    op.create_index(
        "ix_claim_active_expiry",
        "claim",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("state = 'active' AND expires_at IS NOT NULL"),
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
        "hidden_suggestion",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=False),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("variant_key", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "media_type IN ('movie', 'tv')", name=op.f("ck_hidden_suggestion_media_type")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_hidden_suggestion_user_id_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hidden_suggestion")),
    )
    op.create_index(
        "uq_hidden_suggestion_work",
        "hidden_suggestion",
        [
            "user_id",
            "media_type",
            "tmdb_id",
            sa.literal_column("coalesce(season_number, -1)"),
            "variant_key",
        ],
        unique=True,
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
        "release_source",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("trusted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("checkpoint", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.BigInteger(), nullable=True),
        sa.Column("last_batch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_batch_size", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_release_source_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release_source")),
        sa.UniqueConstraint("name", name=op.f("uq_release_source_name")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_release_source_token_hash")),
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
    op.create_table(
        "claim_event",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("claim_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('created', 'renewed', 'extended', 'canceled', 'expired', 'completed')",
            name=op.f("ck_claim_event_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["app_user.id"],
            name=op.f("fk_claim_event_actor_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["claim.id"],
            name=op.f("fk_claim_event_claim_id_claim"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claim_event")),
    )
    op.create_index(op.f("ix_claim_event_claim_id"), "claim_event", ["claim_id"], unique=False)
    op.create_table(
        "outbox_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("claim_id", sa.BigInteger(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["claim.id"],
            name=op.f("fk_outbox_event_claim_id_claim"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_event")),
    )
    op.create_index(op.f("ix_outbox_event_claim_id"), "outbox_event", ["claim_id"], unique=False)
    op.create_index("ix_outbox_event_created_at", "outbox_event", ["created_at"], unique=False)
    op.create_table(
        "sighting",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("source_item_id", sa.String(length=255), nullable=False),
        sa.Column("raw_name", sa.String(length=512), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "external_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("match_status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("match_reason", sa.String(length=64), nullable=True),
        sa.Column("match_detail", sa.Text(), nullable=True),
        sa.Column("parsed", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_id", sa.BigInteger(), nullable=True),
        sa.Column("claim_id", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "match_status IN ('pending', 'matched', 'unresolved', 'ignored', 'dismissed')",
            name=op.f("ck_sighting_match_status"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"], ["claim.id"], name=op.f("fk_sighting_claim_id_claim"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["app_user.id"],
            name=op.f("fk_sighting_confirmed_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["release.id"],
            name=op.f("fk_sighting_release_id_release"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["release_source.id"],
            name=op.f("fk_sighting_source_id_release_source"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sighting")),
        sa.UniqueConstraint(
            "source_id", "source_item_id", name=op.f("uq_sighting_source_id_source_item_id")
        ),
    )
    op.create_index(op.f("ix_sighting_claim_id"), "sighting", ["claim_id"], unique=False)
    op.create_index(
        "ix_sighting_pending",
        "sighting",
        ["next_attempt_at", "id"],
        unique=False,
        postgresql_where=sa.text("match_status = 'pending'"),
    )
    op.create_index(op.f("ix_sighting_release_id"), "sighting", ["release_id"], unique=False)
    op.create_index(
        "ix_sighting_unresolved",
        "sighting",
        ["id"],
        unique=False,
        postgresql_where=sa.text("match_status = 'unresolved'"),
    )
    op.create_table(
        "outbox_delivery",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("consumer", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed')", name=op.f("ck_outbox_delivery_status")
        ),
        sa.ForeignKeyConstraint(
            ["consumer"],
            ["consumer.name"],
            name=op.f("fk_outbox_delivery_consumer_consumer"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["outbox_event.id"],
            name=op.f("fk_outbox_delivery_event_id_outbox_event"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_delivery")),
        sa.UniqueConstraint(
            "event_id", "consumer", name=op.f("uq_outbox_delivery_event_id_consumer")
        ),
    )
    op.create_index(
        "ix_outbox_delivery_due",
        "outbox_delivery",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    # claim and sighting reference each other, so these come after both tables.
    op.create_foreign_key(
        op.f("fk_claim_completed_release_id_release"),
        "claim",
        "release",
        ["completed_release_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_claim_completed_sighting_id_sighting"),
        "claim",
        "sighting",
        ["completed_sighting_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.execute("INSERT INTO catalog_sync_state (id) VALUES (1)")
    op.execute(
        sa.text(
            "INSERT INTO variant_profile (version, definition) VALUES (1, CAST(:d AS jsonb))"
        ).bindparams(d=json.dumps(V1))
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_claim_completed_sighting_id_sighting"), "claim", type_="foreignkey")
    op.drop_constraint(op.f("fk_claim_completed_release_id_release"), "claim", type_="foreignkey")
    op.drop_index(
        "ix_outbox_delivery_due",
        table_name="outbox_delivery",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_table("outbox_delivery")
    op.drop_index(
        "ix_sighting_unresolved",
        table_name="sighting",
        postgresql_where=sa.text("match_status = 'unresolved'"),
    )
    op.drop_index(op.f("ix_sighting_release_id"), table_name="sighting")
    op.drop_index(
        "ix_sighting_pending",
        table_name="sighting",
        postgresql_where=sa.text("match_status = 'pending'"),
    )
    op.drop_index(op.f("ix_sighting_claim_id"), table_name="sighting")
    op.drop_table("sighting")
    op.drop_index("ix_outbox_event_created_at", table_name="outbox_event")
    op.drop_index(op.f("ix_outbox_event_claim_id"), table_name="outbox_event")
    op.drop_table("outbox_event")
    op.drop_index(op.f("ix_claim_event_claim_id"), table_name="claim_event")
    op.drop_table("claim_event")
    op.drop_table("variant_profile")
    op.drop_index(op.f("ix_user_session_user_id"), table_name="user_session")
    op.drop_table("user_session")
    op.drop_table("release_source")
    op.drop_table("instance_setting")
    op.drop_index("uq_hidden_suggestion_work", table_name="hidden_suggestion")
    op.drop_table("hidden_suggestion")
    op.drop_index(
        "uq_claim_active_work", table_name="claim", postgresql_where=sa.text("state = 'active'")
    )
    op.drop_index(op.f("ix_claim_member_id"), table_name="claim")
    op.drop_index(
        "ix_claim_active_expiry",
        table_name="claim",
        postgresql_where=sa.text("state = 'active' AND expires_at IS NOT NULL"),
    )
    op.drop_table("claim")
    op.drop_index(op.f("ix_access_link_user_id"), table_name="access_link")
    op.drop_table("access_link")
    op.drop_index("uq_app_user_username_lower", table_name="app_user")
    op.drop_table("app_user")
    op.drop_index("uq_theme_name_lower", table_name="theme")
    op.drop_table("theme")
    op.drop_index("uq_release_name_key", table_name="release")
    op.drop_index("ix_release_work", table_name="release")
    op.drop_table("release")
    op.drop_table("consumer")
    op.drop_table("catalog_title_genre")
    op.drop_index("ix_catalog_title_imdb_id", table_name="catalog_title")
    op.drop_index("ix_catalog_title_browse", table_name="catalog_title")
    op.drop_table("catalog_title")
    op.drop_table("catalog_sync_state")
    op.drop_table("catalog_season")
    op.drop_table("catalog_genre")
