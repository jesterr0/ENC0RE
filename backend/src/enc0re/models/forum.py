"""Forum module: categories, topics, posts and what each member has read
(docs/scope/forum.md)."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

# Who may start topics in a category, and who sees it.
FORUM_AUDIENCES = ("members", "moderators")
TOPIC_STATES = ("draft", "published")


class ForumCategory(Base):
    __tablename__ = "forum_category"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    # /forum/<slug>; follows the name.
    slug: Mapped[str] = mapped_column(String(70), unique=True)
    description: Mapped[str] = mapped_column(String(300), server_default="")
    position: Mapped[int] = mapped_column(Integer)
    topic_policy: Mapped[str] = mapped_column(String(16), server_default="members")
    # "moderators": a staff room; members get 404 for it and everything in it.
    visibility: Mapped[str] = mapped_column(String(16), server_default="members")
    replies_enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    # Its newest topics show above Browse (decision 3).
    is_news: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Carried in forum.topic_published; announcers skip topics with False.
    announce: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("uq_forum_category_name_lower", func.lower(name), unique=True),
        CheckConstraint("topic_policy IN ('members', 'moderators')", name="topic_policy"),
        CheckConstraint("visibility IN ('members', 'moderators')", name="visibility"),
    )


class ForumTopic(Base):
    __tablename__ = "forum_topic"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # RESTRICT: a category must be emptied before it is deleted.
    category_id: Mapped[int] = mapped_column(ForeignKey("forum_category.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(150))
    author_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    pinned: Mapped[bool] = mapped_column(default=False, server_default="false")
    locked: Mapped[bool] = mapped_column(default=False, server_default="false")
    # A draft is seen only by its author and moderators.
    state: Mapped[str] = mapped_column(String(16), server_default="published")
    # An optional catalog title (decision 5); a season only on a series.
    media_type: Mapped[str | None] = mapped_column(String(8))
    tmdb_id: Mapped[int | None] = mapped_column(BigInteger)
    season: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Denormalised for lists; set when the topic is posted, replied to or published.
    # No foreign keys: forum_post points back here.
    first_post_id: Mapped[int | None] = mapped_column(BigInteger)
    last_post_id: Mapped[int | None] = mapped_column(BigInteger)
    last_post_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    reply_count: Mapped[int] = mapped_column(Integer, server_default="0")

    __table_args__ = (
        Index("ix_forum_topic_title_link", "media_type", "tmdb_id"),
        CheckConstraint("state IN ('draft', 'published')", name="state"),
        CheckConstraint(
            "(media_type IS NULL) = (tmdb_id IS NULL)"
            " AND (media_type IS NULL OR media_type IN ('movie', 'tv'))"
            " AND (season IS NULL OR media_type = 'tv')",
            name="title_link",
        ),
    )


# Category lists: pinned first, then by last activity.
Index(
    "ix_forum_topic_list",
    ForumTopic.category_id,
    ForumTopic.pinned.desc(),
    ForumTopic.last_post_at.desc(),
)


class ForumPost(Base):
    __tablename__ = "forum_post"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("forum_topic.id", ondelete="CASCADE"))
    author_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    # Markdown source; rendered on read (enc0re.markdown).
    body: Mapped[str] = mapped_column(Text)
    # `simple` so search works the same in any language.
    search: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', body)", persisted=True)
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    # A removed post stays as a placeholder ("Removed by …"); moderators can restore it.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))

    __table_args__ = (
        Index("ix_forum_post_topic_id_id", "topic_id", "id"),
        Index("ix_forum_post_search", "search", postgresql_using="gin"),
    )


class ForumRead(Base):
    """The newest post of a topic a member has seen."""

    __tablename__ = "forum_read"

    member_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("forum_topic.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    last_post_id: Mapped[int] = mapped_column(BigInteger)


class ForumReadMark(Base):
    """Mark all read, for the whole forum: nothing that happened before
    `read_before` is new to the member. Without a row, their join time counts."""

    __tablename__ = "forum_read_mark"

    member_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    read_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ForumNewsDismissal(Base):
    __tablename__ = "forum_news_dismissal"

    member_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("forum_topic.id", ondelete="CASCADE"), primary_key=True
    )
