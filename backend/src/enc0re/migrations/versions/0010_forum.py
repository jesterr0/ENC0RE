"""Forum module (docs/scope/forum.md).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04 02:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def _now(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        nullable=nullable,
    )


def _user_fk(table: str, column: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], ["app_user.id"], name=op.f(f"fk_{table}_{column}_app_user"), ondelete=ondelete
    )


def upgrade() -> None:
    op.add_column(
        "member_label",
        sa.Column("forum_moderator", sa.Boolean(), server_default="false", nullable=False),
    )

    op.create_table(
        "forum_category",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("slug", sa.String(length=70), nullable=False),
        sa.Column("description", sa.String(length=300), server_default="", nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("topic_policy", sa.String(length=16), server_default="members", nullable=False),
        sa.Column("visibility", sa.String(length=16), server_default="members", nullable=False),
        sa.Column("replies_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("is_news", sa.Boolean(), server_default="false", nullable=False),
        _now("created_at"),
        sa.CheckConstraint(
            "topic_policy IN ('members', 'moderators')",
            name=op.f("ck_forum_category_topic_policy"),
        ),
        sa.CheckConstraint(
            "visibility IN ('members', 'moderators')", name=op.f("ck_forum_category_visibility")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_category")),
        sa.UniqueConstraint("slug", name=op.f("uq_forum_category_slug")),
    )
    op.create_index(
        "uq_forum_category_name_lower", "forum_category", [sa.text("lower(name)")], unique=True
    )

    op.create_table(
        "forum_topic",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=150), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=True),
        sa.Column("pinned", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("locked", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("state", sa.String(length=16), server_default="published", nullable=False),
        sa.Column("media_type", sa.String(length=8), nullable=True),
        sa.Column("tmdb_id", sa.BigInteger(), nullable=True),
        sa.Column("season", sa.Integer(), nullable=True),
        _now("created_at"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_post_id", sa.BigInteger(), nullable=True),
        sa.Column("last_post_id", sa.BigInteger(), nullable=True),
        _now("last_post_at"),
        sa.Column("reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint("state IN ('draft', 'published')", name=op.f("ck_forum_topic_state")),
        sa.CheckConstraint(
            "(media_type IS NULL) = (tmdb_id IS NULL)"
            " AND (media_type IS NULL OR media_type IN ('movie', 'tv'))"
            " AND (season IS NULL OR media_type = 'tv')",
            name=op.f("ck_forum_topic_title_link"),
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["forum_category.id"],
            name=op.f("fk_forum_topic_category_id_forum_category"),
            ondelete="RESTRICT",
        ),
        _user_fk("forum_topic", "author_id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_topic")),
    )
    op.create_index(
        "ix_forum_topic_list",
        "forum_topic",
        ["category_id", sa.text("pinned DESC"), sa.text("last_post_at DESC")],
    )
    op.create_index("ix_forum_topic_title_link", "forum_topic", ["media_type", "tmdb_id"])

    op.create_table(
        "forum_post",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', body)", persisted=True),
            nullable=False,
        ),
        _now("created_at"),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("edited_by", sa.BigInteger(), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["forum_topic.id"],
            name=op.f("fk_forum_post_topic_id_forum_topic"),
            ondelete="CASCADE",
        ),
        _user_fk("forum_post", "author_id", "SET NULL"),
        _user_fk("forum_post", "edited_by", "SET NULL"),
        _user_fk("forum_post", "removed_by", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_post")),
    )
    op.create_index("ix_forum_post_topic_id_id", "forum_post", ["topic_id", "id"])
    op.create_index("ix_forum_post_search", "forum_post", ["search"], postgresql_using="gin")

    op.create_table(
        "forum_read",
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), nullable=False),
        sa.Column("last_post_id", sa.BigInteger(), nullable=False),
        _user_fk("forum_read", "member_id", "CASCADE"),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["forum_topic.id"],
            name=op.f("fk_forum_read_topic_id_forum_topic"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("member_id", "topic_id", name=op.f("pk_forum_read")),
    )
    op.create_index(op.f("ix_forum_read_topic_id"), "forum_read", ["topic_id"])

    op.create_table(
        "forum_read_mark",
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("read_before", sa.DateTime(timezone=True), nullable=False),
        _user_fk("forum_read_mark", "member_id", "CASCADE"),
        sa.PrimaryKeyConstraint("member_id", name=op.f("pk_forum_read_mark")),
    )

    op.create_table(
        "forum_news_dismissal",
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), nullable=False),
        _user_fk("forum_news_dismissal", "member_id", "CASCADE"),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["forum_topic.id"],
            name=op.f("fk_forum_news_dismissal_topic_id_forum_topic"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("member_id", "topic_id", name=op.f("pk_forum_news_dismissal")),
    )


def downgrade() -> None:
    op.drop_table("forum_news_dismissal")
    op.drop_table("forum_read_mark")
    op.drop_table("forum_read")
    op.drop_table("forum_post")
    op.drop_table("forum_topic")
    op.drop_table("forum_category")
    op.drop_column("member_label", "forum_moderator")
