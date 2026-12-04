"""Forum module (docs/scope/forum.md).

Categories hold topics; a topic is its first post plus replies. Managers, and
members holding a label with "Forum moderator" ticked, moderate everything.
A category can let only moderators start topics, switch replies off, or be a
staff room that members can't see at all (they get 404, as if it didn't
exist). A topic can be a draft, seen only by its author and moderators until
it is published.

Unread: per member and topic, the newest post they have seen. A topic is new
to a member when its last post is newer than that and newer than their
baseline: the last "Mark all read", or the time they joined, so a new member
doesn't start with a wall of "New".

Every way a topic becomes visible goes through `publish_topic()`, which sends
`forum.topic_published` once per topic (consumer contract 1.4). A category's
"Announce" flag rides along so announcers know which topics to post.
"""

from __future__ import annotations

import html
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ColumnElement, and_, func, literal, or_, select, true, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.orm import Session, aliased

from enc0re.event_types import FORUM_TOPIC_PUBLISHED
from enc0re.markdown import render
from enc0re.models import (
    CatalogTitle,
    ForumCategory,
    ForumNewsDismissal,
    ForumPost,
    ForumRead,
    ForumReadMark,
    ForumTopic,
    MemberLabel,
    MemberLabelAssignment,
    User,
)
from enc0re.outbox import iso, publish_event
from enc0re.settings import get_setting

MAX_CATEGORIES = 50
MAX_CATEGORY_NAME = 60
MAX_CATEGORY_DESCRIPTION = 300
MAX_TITLE = 150
MAX_BODY = 20_000
MAX_QUERY = 200
MAX_SEASON = 9999
TOPICS_PER_PAGE = 30
POSTS_PER_PAGE = 25
RESULTS_PER_PAGE = 25
NEWS_COUNT = 3
TITLE_TOPICS = 50
EXCERPT_CHARS = 600
CATEGORY_LOCK = 7_340_010
RESERVED_SLUGS = frozenset({"new", "search"})
# ts_headline markers, swapped for <mark> after escaping.
_HL_START, _HL_STOP = "\x02", "\x03"


class ForumError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


def _not_found(what: str = "topic") -> ForumError:
    return ForumError(404, "not_found", f"No such {what}.")


def _forbidden(message: str = "You can't do that here.") -> ForumError:
    return ForumError(403, "not_allowed", message)


def enabled(db: Session) -> bool:
    return bool(get_setting(db, "forum.enabled"))


def is_moderator(db: Session, user: User) -> bool:
    """Managers, and members with a "Forum moderator" label (decision 1)."""
    if user.is_manager:
        return True
    return bool(
        db.scalar(
            select(
                select(MemberLabelAssignment.user_id)
                .join(MemberLabel, MemberLabel.id == MemberLabelAssignment.label_id)
                .where(
                    MemberLabelAssignment.user_id == user.id,
                    MemberLabel.forum_moderator.is_(True),
                )
                .exists()
            )
        )
    )


@dataclass
class Viewer:
    user: User
    moderator: bool
    # Nothing that happened before this is new to the member.
    baseline: datetime

    @property
    def id(self) -> int:
        return self.user.id


def viewer(db: Session, user: User) -> Viewer:
    mark = db.get(ForumReadMark, user.id)
    return Viewer(
        user=user,
        moderator=is_moderator(db, user),
        baseline=mark.read_before if mark else user.created_at,
    )


# ---------------------------------------------------------------- visibility


def _category_visible(v: Viewer) -> ColumnElement[bool]:
    return true() if v.moderator else ForumCategory.visibility == "members"


def _topic_visible(v: Viewer) -> ColumnElement[bool]:
    """Drafts only for their author and moderators (the category is checked apart)."""
    if v.moderator:
        return true()
    return or_(ForumTopic.state == "published", ForumTopic.author_id == v.id)


def _can_see_category(v: Viewer, category: ForumCategory) -> bool:
    return v.moderator or category.visibility == "members"


def _can_see_topic(v: Viewer, topic: ForumTopic) -> bool:
    return v.moderator or topic.state == "published" or topic.author_id == v.id


def _unread(v: Viewer, read: Any) -> ColumnElement[bool]:
    """Needs `read` (a ForumRead alias) outer-joined for the viewer."""
    return and_(
        ForumTopic.state == "published",
        ForumTopic.last_post_at > v.baseline,
        or_(read.last_post_id.is_(None), ForumTopic.last_post_id > read.last_post_id),
    )


def _read_join(v: Viewer):
    read = aliased(ForumRead)
    on = and_(read.topic_id == ForumTopic.id, read.member_id == v.id)
    return read, on


def get_category(db: Session, v: Viewer, slug_or_id: str | int) -> ForumCategory:
    if isinstance(slug_or_id, int):
        category = db.get(ForumCategory, slug_or_id)
    else:
        category = db.scalar(select(ForumCategory).where(ForumCategory.slug == slug_or_id))
    if category is None or not _can_see_category(v, category):
        raise _not_found("category")
    return category


def get_topic(db: Session, v: Viewer, topic_id: int, *, lock: bool = False) -> ForumTopic:
    query = select(ForumTopic).where(ForumTopic.id == topic_id)
    if lock:
        query = query.with_for_update()
    topic = db.scalar(query)
    if topic is None or not _can_see_topic(v, topic):
        raise _not_found()
    if not _can_see_category(v, db.get(ForumCategory, topic.category_id)):
        raise _not_found()
    return topic


def get_post(db: Session, v: Viewer, post_id: int) -> tuple[ForumPost, ForumTopic]:
    post = db.get(ForumPost, post_id)
    if post is None:
        raise _not_found("post")
    return post, get_topic(db, v, post.topic_id, lock=True)


def unread_count(db: Session, v: Viewer) -> int:
    """Published topics the member can see with posts they haven't seen."""
    read, on = _read_join(v)
    return (
        db.scalar(
            select(func.count())
            .select_from(ForumTopic)
            .join(ForumCategory, ForumCategory.id == ForumTopic.category_id)
            .outerjoin(read, on)
            .where(_category_visible(v), _unread(v, read))
        )
        or 0
    )


# ---------------------------------------------------------------- categories


@dataclass
class LastPost:
    topic_id: int
    topic_title: str
    author: str | None
    at: datetime


@dataclass
class CategoryView:
    category: ForumCategory
    topic_count: int = 0
    post_count: int = 0
    unread: int = 0
    last: LastPost | None = None


def list_categories(db: Session, v: Viewer) -> list[CategoryView]:
    views = {
        c.id: CategoryView(c)
        for c in db.scalars(
            select(ForumCategory)
            .where(_category_visible(v))
            .order_by(ForumCategory.position, ForumCategory.id)
        )
    }
    if not views:
        return []
    read, on = _read_join(v)
    published = ForumTopic.state == "published"
    for category_id, topics, posts, unread in db.execute(
        select(
            ForumTopic.category_id,
            func.count(),
            func.coalesce(func.sum(ForumTopic.reply_count + 1), 0),
            func.count().filter(_unread(v, read)),
        )
        .outerjoin(read, on)
        .where(ForumTopic.category_id.in_(list(views)), published)
        .group_by(ForumTopic.category_id)
    ):
        view = views[category_id]
        view.topic_count, view.post_count, view.unread = topics, int(posts), unread
    last = (
        select(
            ForumTopic.category_id,
            ForumTopic.id,
            ForumTopic.title,
            ForumTopic.last_post_at,
            ForumTopic.last_post_id,
        )
        .where(ForumTopic.category_id.in_(list(views)), published)
        .order_by(ForumTopic.category_id, ForumTopic.last_post_at.desc(), ForumTopic.id.desc())
        .ext(distinct_on(ForumTopic.category_id))
        .subquery()
    )
    for category_id, topic_id, title, at, author in db.execute(
        select(last.c.category_id, last.c.id, last.c.title, last.c.last_post_at, User.username)
        .outerjoin(ForumPost, ForumPost.id == last.c.last_post_id)
        .outerjoin(User, User.id == ForumPost.author_id)
    ):
        views[category_id].last = LastPost(topic_id, title, author, at)
    return list(views.values())


def _slug_base(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "category"


def _unique_slug(db: Session, name: str, category_id: int | None) -> str:
    base = _slug_base(name)
    taken = set(
        db.scalars(
            select(ForumCategory.slug).where(
                ForumCategory.slug.startswith(base), ForumCategory.id != (category_id or 0)
            )
        )
    )
    # /forum/new and /forum/search are pages of their own.
    taken |= RESERVED_SLUGS
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def _text(value: str, name: str, limit: int, *, required: bool) -> str:
    value = value.strip()
    if required and not value:
        raise ForumError(422, "invalid", f"{name} is required.")
    if len(value) > limit:
        raise ForumError(422, "invalid", f"{name} is at most {limit:,} characters.")
    return value


def _audience(value: str, name: str) -> str:
    if value not in ("members", "moderators"):
        raise ForumError(422, "invalid", f"{name} is 'members' or 'moderators'.")
    return value


def _category_name(db: Session, name: str, category_id: int | None) -> str:
    name = _text(name, "Name", MAX_CATEGORY_NAME, required=True)
    clash = db.scalar(
        select(ForumCategory.id).where(
            func.lower(ForumCategory.name) == name.lower(),
            ForumCategory.id != (category_id or 0),
        )
    )
    if clash is not None:
        raise ForumError(409, "name_taken", f"A category named {name!r} already exists.")
    return name


_CATEGORY_FLAGS = ("replies_enabled", "is_news", "announce")


def create_category(db: Session, name: str, **fields: Any) -> ForumCategory:
    db.execute(select(func.pg_advisory_xact_lock(CATEGORY_LOCK)))
    if (db.scalar(select(func.count()).select_from(ForumCategory)) or 0) >= MAX_CATEGORIES:
        raise ForumError(409, "limit_reached", f"At most {MAX_CATEGORIES} categories.")
    name = _category_name(db, name, None)
    category = ForumCategory(
        name=name,
        slug=_unique_slug(db, name, None),
        description="",
        position=(db.scalar(select(func.max(ForumCategory.position))) or 0) + 1,
        topic_policy="members",
        visibility="members",
        replies_enabled=True,
        is_news=False,
        announce=False,
    )
    db.add(category)
    _apply_category(category, fields)
    db.flush()
    return category


def update_category(db: Session, category: ForumCategory, **fields: Any) -> ForumCategory:
    db.execute(select(func.pg_advisory_xact_lock(CATEGORY_LOCK)))
    if "name" in fields:
        category.name = _category_name(db, fields.pop("name"), category.id)
        category.slug = _unique_slug(db, category.name, category.id)
    _apply_category(category, fields)
    db.flush()
    return category


def _apply_category(category: ForumCategory, fields: dict[str, Any]) -> None:
    if "description" in fields:
        category.description = _text(
            fields["description"], "Description", MAX_CATEGORY_DESCRIPTION, required=False
        )
    if "topic_policy" in fields:
        category.topic_policy = _audience(fields["topic_policy"], "Who can start topics")
    if "visibility" in fields:
        category.visibility = _audience(fields["visibility"], "Visibility")
    for flag in _CATEGORY_FLAGS:
        if flag in fields:
            setattr(category, flag, bool(fields[flag]))


def reorder_categories(db: Session, ids: list[int]) -> None:
    existing = set(db.scalars(select(ForumCategory.id).with_for_update()))
    if len(ids) != len(set(ids)) or set(ids) != existing:
        raise ForumError(422, "invalid", "Send every category's id exactly once.")
    for position, category_id in enumerate(ids, start=1):
        db.execute(
            update(ForumCategory).where(ForumCategory.id == category_id).values(position=position)
        )


def delete_category(db: Session, category: ForumCategory) -> None:
    """Only an empty category: years of threads never go by accident."""
    db.execute(select(ForumCategory.id).where(ForumCategory.id == category.id).with_for_update())
    if db.scalar(select(ForumTopic.id).where(ForumTopic.category_id == category.id).limit(1)):
        raise ForumError(409, "category_not_empty", "Move or delete this category's topics first.")
    db.delete(category)


# ---------------------------------------------------------------- topic lists


@dataclass
class TitleLink:
    media_type: str
    tmdb_id: int
    season: int | None
    title: str | None
    year: int | None


@dataclass
class TopicRow:
    topic: ForumTopic
    category: ForumCategory
    author: str | None
    last_author: str | None
    unread: bool
    link: TitleLink | None = None


def _links(db: Session, topics: list[ForumTopic]) -> dict[int, TitleLink]:
    keys = {(t.media_type, t.tmdb_id) for t in topics if t.media_type and t.tmdb_id}
    if not keys:
        return {}
    names = {
        (m, i): (title, date.year if date else None)
        for m, i, title, date in db.execute(
            select(
                CatalogTitle.media_type,
                CatalogTitle.tmdb_id,
                CatalogTitle.title,
                CatalogTitle.release_date,
            ).where(
                or_(
                    *(
                        and_(CatalogTitle.media_type == m, CatalogTitle.tmdb_id == i)
                        for m, i in keys
                    )
                )
            )
        )
    }
    links = {}
    for t in topics:
        if t.media_type and t.tmdb_id:
            title, year = names.get((t.media_type, t.tmdb_id), (None, None))
            links[t.id] = TitleLink(t.media_type, t.tmdb_id, t.season, title, year)
    return links


def _topic_rows(db: Session, v: Viewer, query) -> list[TopicRow]:
    read, on = _read_join(v)
    author = aliased(User)
    last_author = aliased(User)
    last_post = aliased(ForumPost)
    rows = [
        TopicRow(topic, category, a, la, bool(unread))
        for topic, category, a, la, unread in db.execute(
            query.add_columns(
                ForumCategory,
                author.username,
                last_author.username,
                _unread(v, read),
            )
            .join(ForumCategory, ForumCategory.id == ForumTopic.category_id)
            .outerjoin(read, on)
            .outerjoin(author, author.id == ForumTopic.author_id)
            .outerjoin(last_post, last_post.id == ForumTopic.last_post_id)
            .outerjoin(last_author, last_author.id == last_post.author_id)
        )
    ]
    links = _links(db, [r.topic for r in rows])
    for row in rows:
        row.link = links.get(row.topic.id)
    return rows


def pages(total: int, per_page: int) -> int:
    return max(1, math.ceil(total / per_page))


def list_topics(
    db: Session, v: Viewer, category: ForumCategory, page: int
) -> tuple[list[TopicRow], int]:
    """A page of a category's topics: pinned first, then by last activity."""
    where = (ForumTopic.category_id == category.id, _topic_visible(v))
    total = db.scalar(select(func.count()).select_from(ForumTopic).where(*where)) or 0
    query = (
        select(ForumTopic)
        .where(*where)
        .order_by(ForumTopic.pinned.desc(), ForumTopic.last_post_at.desc(), ForumTopic.id.desc())
        .limit(TOPICS_PER_PAGE)
        .offset((max(page, 1) - 1) * TOPICS_PER_PAGE)
    )
    return _topic_rows(db, v, query), total


def title_topics(db: Session, v: Viewer, media_type: str, tmdb_id: int) -> list[TopicRow]:
    """Published topics linked to a title, newest activity first (decision 5)."""
    query = (
        select(ForumTopic)
        .where(
            ForumTopic.media_type == media_type,
            ForumTopic.tmdb_id == tmdb_id,
            ForumTopic.state == "published",
            _category_visible(v),
        )
        .order_by(ForumTopic.last_post_at.desc(), ForumTopic.id.desc())
        .limit(TITLE_TOPICS)
    )
    return _topic_rows(db, v, query)


# ---------------------------------------------------------------- a topic's posts


@dataclass
class PostView:
    post: ForumPost
    author: str | None
    edited_by: str | None
    removed_by: str | None


@dataclass
class TopicPage:
    row: TopicRow
    posts: list[PostView] = field(default_factory=list)
    page: int = 1
    total: int = 0
    first_unread_post_id: int | None = None


def _page_of(db: Session, topic_id: int, post_id: int) -> int:
    position = (
        db.scalar(
            select(func.count())
            .select_from(ForumPost)
            .where(ForumPost.topic_id == topic_id, ForumPost.id <= post_id)
        )
        or 1
    )
    return math.ceil(position / POSTS_PER_PAGE)


def first_unread(db: Session, v: Viewer, topic: ForumTopic) -> int | None:
    seen = db.scalar(
        select(ForumRead.last_post_id).where(
            ForumRead.member_id == v.id, ForumRead.topic_id == topic.id
        )
    )
    return db.scalar(
        select(func.min(ForumPost.id)).where(
            ForumPost.topic_id == topic.id,
            ForumPost.id > (seen or 0),
            ForumPost.created_at > v.baseline,
        )
    )


def topic_page(
    db: Session,
    v: Viewer,
    topic: ForumTopic,
    *,
    page: int | None = None,
    post_id: int | None = None,
    unread: bool = False,
) -> TopicPage:
    """One page of posts. `post_id` lands on that post's page; `unread` on the
    first post the member hasn't seen (or the last page)."""
    total = (
        db.scalar(select(func.count()).select_from(ForumPost).where(ForumPost.topic_id == topic.id))
        or 0
    )
    last_page = pages(total, POSTS_PER_PAGE)
    first_new = first_unread(db, v, topic) if topic.state == "published" else None
    if post_id is not None:
        belongs = db.scalar(
            select(ForumPost.id).where(ForumPost.id == post_id, ForumPost.topic_id == topic.id)
        )
        if belongs is None:
            raise _not_found("post")
        page = _page_of(db, topic.id, post_id)
    elif unread:
        page = _page_of(db, topic.id, first_new) if first_new else last_page
    page = min(max(page or 1, 1), last_page)
    author, editor, remover = aliased(User), aliased(User), aliased(User)
    posts = [
        PostView(post, a, e, r)
        for post, a, e, r in db.execute(
            select(ForumPost, author.username, editor.username, remover.username)
            .outerjoin(author, author.id == ForumPost.author_id)
            .outerjoin(editor, editor.id == ForumPost.edited_by)
            .outerjoin(remover, remover.id == ForumPost.removed_by)
            .where(ForumPost.topic_id == topic.id)
            .order_by(ForumPost.id)
            .limit(POSTS_PER_PAGE)
            .offset((page - 1) * POSTS_PER_PAGE)
        )
    ]
    row = _topic_rows(db, v, select(ForumTopic).where(ForumTopic.id == topic.id))[0]
    return TopicPage(row, posts, page, total, first_new)


# ---------------------------------------------------------------- permissions


@dataclass
class TopicRights:
    reply: bool
    edit: bool
    moderate: bool
    delete: bool
    publish: bool


def topic_rights(v: Viewer, topic: ForumTopic, category: ForumCategory) -> TopicRights:
    own = topic.author_id == v.id
    published = topic.state == "published"
    return TopicRights(
        reply=published and (v.moderator or (not topic.locked and category.replies_enabled)),
        edit=v.moderator or (own and not topic.locked),
        moderate=v.moderator,
        delete=v.moderator or (own and topic.reply_count == 0),
        publish=not published and (v.moderator or own),
    )


def can_edit_post(v: Viewer, topic: ForumTopic, post: ForumPost) -> bool:
    if v.moderator:
        return True
    return post.author_id == v.id and not topic.locked and post.removed_at is None


def can_remove_post(v: Viewer, topic: ForumTopic, post: ForumPost) -> bool:
    if post.id == topic.first_post_id or post.removed_at is not None:
        return False
    return v.moderator or (post.author_id == v.id and not topic.locked)


# ---------------------------------------------------------------- writing


def _body(value: str) -> str:
    return _text(value, "Post", MAX_BODY, required=True)


def _title(value: str) -> str:
    return _text(value, "Title", MAX_TITLE, required=True)


def _link(db: Session, link: dict[str, Any] | None) -> tuple[str | None, int | None, int | None]:
    """(media_type, tmdb_id, season) of a catalog title, or all None."""
    if not link:
        return None, None, None
    media_type, tmdb_id, season = link.get("media_type"), link.get("tmdb_id"), link.get("season")
    if media_type not in ("movie", "tv") or not isinstance(tmdb_id, int):
        raise ForumError(422, "invalid", "A linked title needs a media type and a TMDB id.")
    if season is not None and (media_type != "tv" or not 0 <= season <= MAX_SEASON):
        raise ForumError(
            422, "invalid", f"A season is only for a series, and between 0 and {MAX_SEASON}."
        )
    if db.get(CatalogTitle, (media_type, tmdb_id)) is None:
        raise ForumError(422, "unknown_title", "That title isn't in the catalog.")
    return media_type, tmdb_id, season


def _mark_read(db: Session, member_id: int, topic_id: int, post_id: int) -> None:
    stmt = insert(ForumRead).values(member_id=member_id, topic_id=topic_id, last_post_id=post_id)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[ForumRead.member_id, ForumRead.topic_id],
            set_={
                "last_post_id": func.greatest(ForumRead.last_post_id, stmt.excluded.last_post_id)
            },
        )
    )


def publish_topic(db: Session, topic: ForumTopic) -> None:
    """Make a topic visible, bump it to the top of its category and send
    `forum.topic_published` (consumer contract 1.4).

    The only place a topic becomes visible (created published, or a draft
    published), in the caller's transaction, and a topic is never unpublished,
    so the event goes out once per topic. It goes out for every category:
    `category.announce` tells announcers whether to post it, and
    `category.visibility` tells everyone whether it came from a staff room.
    Moving a topic later, or editing it, sends nothing.
    """
    now = db.scalar(select(func.now()))
    topic.state = "published"
    topic.published_at = now
    topic.last_post_at = now
    category = db.get(ForumCategory, topic.category_id)
    first = db.get(ForumPost, topic.first_post_id)
    author = db.get(User, topic.author_id) if topic.author_id is not None else None
    assert category is not None and first is not None
    publish_event(
        db,
        FORUM_TOPIC_PUBLISHED,
        category={
            "id": category.id,
            "name": category.name,
            "slug": category.slug,
            "visibility": category.visibility,
            "news": category.is_news,
            "announce": category.announce,
        },
        topic={
            "id": topic.id,
            "title": topic.title,
            "path": f"/forum/{category.slug}/{topic.id}",
            "author": author.username if author else None,
            "body": first.body,
            "published_at": iso(now),
        },
    )


def create_topic(
    db: Session,
    v: Viewer,
    category: ForumCategory,
    title: str,
    body: str,
    *,
    draft: bool = False,
    link: dict[str, Any] | None = None,
) -> ForumTopic:
    if category.topic_policy == "moderators" and not v.moderator:
        raise _forbidden("Only moderators start topics in this category.")
    media_type, tmdb_id, season = _link(db, link)
    topic = ForumTopic(
        category_id=category.id,
        title=_title(title),
        author_id=v.id,
        state="draft",
        media_type=media_type,
        tmdb_id=tmdb_id,
        season=season,
    )
    db.add(topic)
    db.flush()
    post = ForumPost(topic_id=topic.id, author_id=v.id, body=_body(body))
    db.add(post)
    db.flush()
    topic.first_post_id = topic.last_post_id = post.id
    if not draft:
        publish_topic(db, topic)
    db.flush()
    _mark_read(db, v.id, topic.id, post.id)
    db.refresh(topic)
    return topic


def publish_draft(db: Session, v: Viewer, topic: ForumTopic) -> ForumTopic:
    if topic.state == "published":
        raise ForumError(409, "already_published", "This topic is already published.")
    if not (v.moderator or topic.author_id == v.id):
        raise _forbidden()
    publish_topic(db, topic)
    db.flush()
    db.refresh(topic)
    return topic


def reply(db: Session, v: Viewer, topic: ForumTopic, body: str) -> ForumPost:
    """`topic` must be locked FOR UPDATE (get_topic(lock=True))."""
    category = db.get(ForumCategory, topic.category_id)
    if topic.state != "published":
        raise ForumError(409, "topic_draft", "Publish the topic before replying.")
    if not v.moderator:
        if topic.locked:
            raise ForumError(409, "topic_locked", "This topic is locked.")
        if not category.replies_enabled:
            raise ForumError(409, "replies_disabled", "Replies are off in this category.")
    post = ForumPost(topic_id=topic.id, author_id=v.id, body=_body(body))
    db.add(post)
    db.flush()
    db.refresh(post)
    topic.last_post_id = post.id
    topic.last_post_at = post.created_at
    topic.reply_count = ForumTopic.reply_count + 1
    db.flush()
    _mark_read(db, v.id, topic.id, post.id)
    return post


def edit_post(db: Session, v: Viewer, topic: ForumTopic, post: ForumPost, body: str) -> ForumPost:
    if not can_edit_post(v, topic, post):
        if post.author_id == v.id and topic.locked:
            raise ForumError(409, "topic_locked", "This topic is locked.")
        raise _forbidden("You can only edit your own posts.")
    post.body = _body(body)
    post.edited_at = func.now()
    post.edited_by = v.id
    db.flush()
    db.refresh(post)
    return post


def update_topic(db: Session, v: Viewer, topic: ForumTopic, **fields: Any) -> ForumTopic:
    """Title and link: the author (unless locked) or a moderator. Pin, lock
    and move: moderators."""
    if {"title", "link"} & fields.keys():
        if not (v.moderator or (topic.author_id == v.id and not topic.locked)):
            raise _forbidden("You can only edit your own topics.")
        if "title" in fields:
            topic.title = _title(fields["title"])
        if "link" in fields:
            topic.media_type, topic.tmdb_id, topic.season = _link(db, fields["link"])
    moderation = {"pinned", "locked", "category_id"} & fields.keys()
    if moderation and not v.moderator:
        raise _forbidden("Only moderators pin, lock or move topics.")
    for flag in ("pinned", "locked"):
        if flag in fields:
            setattr(topic, flag, bool(fields[flag]))
    if "category_id" in fields:
        if db.get(ForumCategory, fields["category_id"]) is None:
            raise _not_found("category")
        topic.category_id = fields["category_id"]
    db.flush()
    db.refresh(topic)
    return topic


def delete_topic(db: Session, v: Viewer, topic: ForumTopic) -> None:
    if not topic_rights(v, topic, db.get(ForumCategory, topic.category_id)).delete:
        raise _forbidden("Only moderators delete a topic that has replies.")
    db.delete(topic)


def remove_post(db: Session, v: Viewer, topic: ForumTopic, post: ForumPost) -> ForumPost:
    if post.id == topic.first_post_id:
        raise ForumError(409, "first_post", "Delete the topic to remove its first post.")
    if post.removed_at is not None:
        return post
    if not can_remove_post(v, topic, post):
        raise _forbidden("You can only remove your own posts.")
    post.removed_at = func.now()
    post.removed_by = v.id
    db.flush()
    db.refresh(post)
    return post


def restore_post(db: Session, v: Viewer, post: ForumPost) -> ForumPost:
    if not v.moderator:
        raise _forbidden("Only moderators restore posts.")
    post.removed_at = None
    post.removed_by = None
    db.flush()
    return post


# ---------------------------------------------------------------- reading marks


def mark_read(db: Session, v: Viewer, topic: ForumTopic, post_id: int) -> None:
    belongs = db.scalar(
        select(ForumPost.id).where(ForumPost.id == post_id, ForumPost.topic_id == topic.id)
    )
    if belongs is None:
        raise _not_found("post")
    _mark_read(db, v.id, topic.id, post_id)


def mark_all_read(db: Session, v: Viewer, category: ForumCategory | None = None) -> None:
    if category is None:
        stmt = insert(ForumReadMark).values(member_id=v.id, read_before=func.now())
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=[ForumReadMark.member_id], set_={"read_before": func.now()}
            )
        )
        return
    topics = select(literal(v.id, BigInteger), ForumTopic.id, ForumTopic.last_post_id).where(
        ForumTopic.category_id == category.id,
        ForumTopic.state == "published",
        ForumTopic.last_post_id.is_not(None),
    )
    stmt = insert(ForumRead).from_select(["member_id", "topic_id", "last_post_id"], topics)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[ForumRead.member_id, ForumRead.topic_id],
            set_={
                "last_post_id": func.greatest(ForumRead.last_post_id, stmt.excluded.last_post_id)
            },
        )
    )


# ---------------------------------------------------------------- search


@dataclass
class SearchHit:
    post_id: int
    topic_id: int
    topic_title: str
    category_name: str
    category_slug: str
    author: str | None
    created_at: datetime
    snippet_html: str


def _snippet(text: str) -> str:
    escaped = html.escape(text)
    return escaped.replace(_HL_START, "<mark>").replace(_HL_STOP, "</mark>")


def search(db: Session, v: Viewer, q: str, page: int) -> tuple[list[SearchHit], int]:
    """Posts whose text matches, or a topic's first post when its title does.
    Removed posts and drafts are never found."""
    q = q.strip()[:MAX_QUERY]
    if not q:
        return [], 0
    tsq = func.websearch_to_tsquery("simple", q)
    where = (
        ForumPost.removed_at.is_(None),
        ForumTopic.state == "published",
        _category_visible(v),
        or_(
            ForumPost.search.op("@@")(tsq),
            and_(
                ForumPost.id == ForumTopic.first_post_id,
                func.to_tsvector("simple", ForumTopic.title).op("@@")(tsq),
            ),
        ),
    )
    base = (
        select(ForumPost)
        .join(ForumTopic, ForumTopic.id == ForumPost.topic_id)
        .join(ForumCategory, ForumCategory.id == ForumTopic.category_id)
        .where(*where)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    options = f"StartSel={_HL_START}, StopSel={_HL_STOP}, MaxWords=35, MinWords=15"
    rows = db.execute(
        base.with_only_columns(
            ForumPost.id,
            ForumTopic.id,
            ForumTopic.title,
            ForumCategory.name,
            ForumCategory.slug,
            User.username,
            ForumPost.created_at,
            func.ts_headline("simple", ForumPost.body, tsq, options),
        )
        .outerjoin(User, User.id == ForumPost.author_id)
        .order_by(func.ts_rank(ForumPost.search, tsq).desc(), ForumPost.id.desc())
        .limit(RESULTS_PER_PAGE)
        .offset((max(page, 1) - 1) * RESULTS_PER_PAGE)
    )
    return [
        SearchHit(pid, tid, title, cname, cslug, author, at, _snippet(snippet or ""))
        for pid, tid, title, cname, cslug, author, at, snippet in rows
    ], total


# ---------------------------------------------------------------- News (decision 3)


@dataclass
class NewsItem:
    topic: ForumTopic
    category: ForumCategory
    author: str | None
    excerpt_html: str


def excerpt(body: str) -> str:
    """The first paragraph (block) of a post's Markdown, rendered."""
    first = re.split(r"\n\s*\n", body.strip(), maxsplit=1)[0]
    return render(first[:EXCERPT_CHARS])


def news(db: Session, v: Viewer) -> list[NewsItem]:
    """The newest published topics of News categories, without the ones the
    member dismissed. Dismissing doesn't pull older topics up."""
    rows = db.execute(
        select(ForumTopic, ForumCategory, User.username, ForumPost.body)
        .join(ForumCategory, ForumCategory.id == ForumTopic.category_id)
        .join(ForumPost, ForumPost.id == ForumTopic.first_post_id)
        .outerjoin(User, User.id == ForumTopic.author_id)
        .where(
            ForumCategory.is_news.is_(True),
            ForumTopic.state == "published",
            _category_visible(v),
        )
        .order_by(ForumTopic.published_at.desc(), ForumTopic.id.desc())
        .limit(NEWS_COUNT)
    ).all()
    if not rows:
        return []
    dismissed = set(
        db.scalars(
            select(ForumNewsDismissal.topic_id).where(
                ForumNewsDismissal.member_id == v.id,
                ForumNewsDismissal.topic_id.in_([r[0].id for r in rows]),
            )
        )
    )
    return [
        NewsItem(topic, category, author, excerpt(body))
        for topic, category, author, body in rows
        if topic.id not in dismissed
    ]


def dismiss_news(db: Session, v: Viewer, topic: ForumTopic) -> None:
    db.execute(
        insert(ForumNewsDismissal)
        .values(member_id=v.id, topic_id=topic.id)
        .on_conflict_do_nothing()
    )
