"""Forum module routes (docs/scope/forum.md).

Every route but the settings answers 404 `module_disabled` while the module is
off, for every role. Every permission is checked here (through enc0re.forum),
not only hidden in the page: PROJECT_PLAN, "permissions apply to both the
page and API". A category a member can't see answers 404, as if it didn't
exist.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from enc0re import activity, forum
from enc0re.forum import (
    MAX_BODY,
    MAX_CATEGORIES,
    MAX_CATEGORY_DESCRIPTION,
    MAX_CATEGORY_NAME,
    MAX_QUERY,
    MAX_TITLE,
    POSTS_PER_PAGE,
    RESULTS_PER_PAGE,
    TOPICS_PER_PAGE,
    CategoryView,
    ForumError,
    PostView,
    TopicRow,
    Viewer,
)
from enc0re.markdown import render
from enc0re.models import ForumCategory, ForumTopic, User
from enc0re.settings import get_setting, set_setting
from enc0re.web.deps import Admin, CurrentUser, Db, Manager

router = APIRouter(prefix="/forum", tags=["forum"])


def require_enabled(db: Db) -> None:
    if not forum.enabled(db):
        raise ForumError(404, "module_disabled", "The forum is off.")


Enabled = [Depends(require_enabled)]
# Slack over the stored limits, so the trimmed text is what gets checked (enc0re.forum).
SLACK = 1000


def get_viewer(db: Db, user: CurrentUser) -> Viewer:
    return forum.viewer(db, user)


ForumViewer = Annotated[Viewer, Depends(get_viewer)]
Audience = Literal["members", "moderators"]


# ---------------------------------------------------------------- settings


class SettingsOut(BaseModel):
    enabled: bool


class SettingsPatch(BaseModel):
    enabled: bool | None = None


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Db, _manager: Manager) -> SettingsOut:
    return SettingsOut(enabled=bool(get_setting(db, "forum.enabled")))


@router.patch("/settings", response_model=SettingsOut)
def patch_settings(body: SettingsPatch, db: Db, manager: Admin) -> SettingsOut:
    with activity.watch_settings(db, manager, "settings.forum", ("forum.enabled",)):
        if body.enabled is not None:
            set_setting(db, "forum.enabled", body.enabled, actor_id=manager.id)
    return SettingsOut(enabled=bool(get_setting(db, "forum.enabled")))


# ---------------------------------------------------------------- categories


class CategoryBrief(BaseModel):
    id: int
    name: str
    slug: str
    description: str
    topic_policy: Audience
    visibility: Audience
    replies_enabled: bool
    is_news: bool
    announce: bool
    # Whether the caller may start a topic here.
    can_start: bool


class LastOut(BaseModel):
    topic_id: int
    topic_title: str
    author: str | None
    at: datetime


class CategoryOut(CategoryBrief):
    position: int
    topic_count: int
    post_count: int
    unread: int
    last: LastOut | None


class CategoriesOut(BaseModel):
    categories: list[CategoryOut]
    moderator: bool
    unread: int
    limits: dict[str, int]


def brief(v: Viewer, c: ForumCategory) -> CategoryBrief:
    return CategoryBrief(
        id=c.id,
        name=c.name,
        slug=c.slug,
        description=c.description,
        topic_policy=c.topic_policy,
        visibility=c.visibility,
        replies_enabled=c.replies_enabled,
        is_news=c.is_news,
        announce=c.announce,
        can_start=v.moderator or c.topic_policy == "members",
    )


def category_out(v: Viewer, view: CategoryView) -> CategoryOut:
    last = view.last
    return CategoryOut(
        **brief(v, view.category).model_dump(),
        position=view.category.position,
        topic_count=view.topic_count,
        post_count=view.post_count,
        unread=view.unread,
        last=LastOut(**last.__dict__) if last else None,
    )


LIMITS = {
    "categories": MAX_CATEGORIES,
    "category_name": MAX_CATEGORY_NAME,
    "category_description": MAX_CATEGORY_DESCRIPTION,
    "title": MAX_TITLE,
    "body": MAX_BODY,
    "topics_per_page": TOPICS_PER_PAGE,
    "posts_per_page": POSTS_PER_PAGE,
}


@router.get("/categories", response_model=CategoriesOut, dependencies=Enabled)
def get_categories(db: Db, v: ForumViewer) -> CategoriesOut:
    return CategoriesOut(
        categories=[category_out(v, x) for x in forum.list_categories(db, v)],
        moderator=v.moderator,
        unread=forum.unread_count(db, v),
        limits=LIMITS,
    )


class CategoryIn(BaseModel):
    name: str = Field(max_length=MAX_CATEGORY_NAME + SLACK)
    description: str = Field(default="", max_length=MAX_CATEGORY_DESCRIPTION + SLACK)
    topic_policy: Audience = "members"
    visibility: Audience = "members"
    replies_enabled: bool = True
    is_news: bool = False
    announce: bool = False


class CategoryPatch(BaseModel):
    name: str | None = Field(default=None, max_length=MAX_CATEGORY_NAME + SLACK)
    description: str | None = Field(default=None, max_length=MAX_CATEGORY_DESCRIPTION + SLACK)
    topic_policy: Audience | None = None
    visibility: Audience | None = None
    replies_enabled: bool | None = None
    is_news: bool | None = None
    announce: bool | None = None


class OrderIn(BaseModel):
    ids: list[int] = Field(max_length=MAX_CATEGORIES)


def _category(db: Db, category_id: int) -> ForumCategory:
    category = db.get(ForumCategory, category_id)
    if category is None:
        raise ForumError(404, "not_found", "No such category.")
    return category


@router.post(
    "/categories",
    response_model=CategoryBrief,
    status_code=status.HTTP_201_CREATED,
    dependencies=Enabled,
)
def post_category(body: CategoryIn, db: Db, manager: Manager) -> CategoryBrief:
    fields = body.model_dump()
    category = forum.create_category(db, fields.pop("name"), **fields)
    db.flush()
    activity.record(
        db, manager, "forum.category_created", ("forum_category", category.id, category.name)
    )
    return brief(forum.viewer(db, manager), category)


CATEGORY_FIELDS = (
    "name",
    "description",
    "topic_policy",
    "visibility",
    "replies_enabled",
    "is_news",
    "announce",
)


def _moderator(db: Db, v: Viewer) -> User:
    user = db.get(User, v.id)
    assert user is not None  # the viewer is the signed-in member
    return user


def _topic_target(topic: ForumTopic) -> tuple[str, int, str]:
    return ("forum_topic", topic.id, topic.title)


@router.patch("/categories/{category_id}", response_model=CategoryBrief, dependencies=Enabled)
def patch_category(
    category_id: int, body: CategoryPatch, db: Db, manager: Manager
) -> CategoryBrief:
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    category = _category(db, category_id)
    before = {f: getattr(category, f) for f in CATEGORY_FIELDS}
    category = forum.update_category(db, category, **fields)
    diff = activity.changes(before, {f: getattr(category, f) for f in CATEGORY_FIELDS})
    if diff:
        activity.record(
            db,
            manager,
            "forum.category_edited",
            ("forum_category", category.id, category.name),
            changes=diff,
        )
    return brief(forum.viewer(db, manager), category)


@router.delete(
    "/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled
)
def delete_category(category_id: int, db: Db, manager: Manager) -> None:
    category = _category(db, category_id)
    forum.delete_category(db, category)
    activity.record(
        db, manager, "forum.category_deleted", ("forum_category", category.id, category.name)
    )


@router.put("/categories/order", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled)
def put_order(body: OrderIn, db: Db, manager: Manager) -> None:
    forum.reorder_categories(db, body.ids)
    activity.record(db, manager, "forum.categories_reordered")


# ---------------------------------------------------------------- topic lists


class LinkIn(BaseModel):
    media_type: Literal["movie", "tv"]
    tmdb_id: int
    season: int | None = None


class LinkOut(LinkIn):
    # From the catalog; None if the title has since left it.
    title: str | None
    year: int | None


class CategoryRef(BaseModel):
    id: int
    name: str
    slug: str


class TopicRowOut(BaseModel):
    id: int
    title: str
    category: CategoryRef
    author: str | None
    state: Literal["draft", "published"]
    pinned: bool
    locked: bool
    created_at: datetime
    published_at: datetime | None
    reply_count: int
    last_post_id: int | None
    last_post_at: datetime
    last_author: str | None
    # New posts since the member last read it.
    unread: bool
    link: LinkOut | None


def row_out(row: TopicRow) -> TopicRowOut:
    t, c = row.topic, row.category
    return TopicRowOut(
        id=t.id,
        title=t.title,
        category=CategoryRef(id=c.id, name=c.name, slug=c.slug),
        author=row.author,
        state=t.state,
        pinned=t.pinned,
        locked=t.locked,
        created_at=t.created_at,
        published_at=t.published_at,
        reply_count=t.reply_count,
        last_post_id=t.last_post_id,
        last_post_at=t.last_post_at,
        last_author=row.last_author,
        unread=row.unread,
        link=LinkOut(**row.link.__dict__) if row.link else None,
    )


class TopicsOut(BaseModel):
    category: CategoryBrief
    topics: list[TopicRowOut]
    page: int
    pages: int
    total: int
    moderator: bool


@router.get("/categories/{slug}/topics", response_model=TopicsOut, dependencies=Enabled)
def get_topics(db: Db, v: ForumViewer, slug: str, page: int = Query(default=1, ge=1)) -> TopicsOut:
    category = forum.get_category(db, v, slug)
    rows, total = forum.list_topics(db, v, category, page)
    return TopicsOut(
        category=brief(v, category),
        topics=[row_out(r) for r in rows],
        page=page,
        pages=forum.pages(total, TOPICS_PER_PAGE),
        total=total,
        moderator=v.moderator,
    )


class TopicIn(BaseModel):
    title: str = Field(max_length=MAX_TITLE + SLACK)
    body: str = Field(max_length=MAX_BODY + SLACK)
    # A draft is seen only by its author and moderators until published.
    draft: bool = False
    link: LinkIn | None = None


class CreatedOut(BaseModel):
    id: int
    post_id: int
    category_slug: str
    state: Literal["draft", "published"]


@router.post(
    "/categories/{slug}/topics",
    response_model=CreatedOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=Enabled,
)
def post_topic(slug: str, body: TopicIn, db: Db, v: ForumViewer) -> CreatedOut:
    category = forum.get_category(db, v, slug)
    topic = forum.create_topic(
        db,
        v,
        category,
        body.title,
        body.body,
        draft=body.draft,
        link=body.link.model_dump() if body.link else None,
    )
    return CreatedOut(
        id=topic.id, post_id=topic.first_post_id, category_slug=category.slug, state=topic.state
    )


class TitleTopicsOut(BaseModel):
    topics: list[TopicRowOut]


@router.get("/titles/{media_type}/{tmdb_id}", response_model=TitleTopicsOut, dependencies=Enabled)
def get_title_topics(
    media_type: Literal["movie", "tv"], tmdb_id: int, db: Db, v: ForumViewer
) -> TitleTopicsOut:
    return TitleTopicsOut(
        topics=[row_out(r) for r in forum.title_topics(db, v, media_type, tmdb_id)]
    )


# ---------------------------------------------------------------- a topic


class RightsOut(BaseModel):
    reply: bool
    edit: bool
    moderate: bool
    delete: bool
    publish: bool


class PostOut(BaseModel):
    id: int
    author: str | None
    # Empty for a removed post unless the caller moderates.
    body: str
    body_html: str
    created_at: datetime
    edited_at: datetime | None
    edited_by: str | None
    removed: bool
    removed_at: datetime | None
    removed_by: str | None
    first: bool
    can_edit: bool
    can_remove: bool
    can_restore: bool


class TopicOut(BaseModel):
    topic: TopicRowOut
    category: CategoryBrief
    posts: list[PostOut]
    page: int
    pages: int
    total: int
    first_unread_post_id: int | None
    rights: RightsOut


def post_out(v: Viewer, topic: ForumTopic, view: PostView) -> PostOut:
    p = view.post
    removed = p.removed_at is not None
    shown = not removed or v.moderator
    return PostOut(
        id=p.id,
        author=view.author,
        body=p.body if shown else "",
        body_html=render(p.body) if shown else "",
        created_at=p.created_at,
        edited_at=p.edited_at,
        edited_by=view.edited_by,
        removed=removed,
        removed_at=p.removed_at,
        removed_by=view.removed_by,
        first=p.id == topic.first_post_id,
        can_edit=forum.can_edit_post(v, topic, p),
        can_remove=forum.can_remove_post(v, topic, p),
        can_restore=removed and v.moderator,
    )


@router.get("/topics/{topic_id}", response_model=TopicOut, dependencies=Enabled)
def get_topic(
    topic_id: int,
    db: Db,
    v: ForumViewer,
    page: int | None = Query(default=None, ge=1),
    post: int | None = None,
    unread: bool = False,
) -> TopicOut:
    topic = forum.get_topic(db, v, topic_id)
    view = forum.topic_page(db, v, topic, page=page, post_id=post, unread=unread)
    category = view.row.category
    return TopicOut(
        topic=row_out(view.row),
        category=brief(v, category),
        posts=[post_out(v, topic, p) for p in view.posts],
        page=view.page,
        pages=forum.pages(view.total, POSTS_PER_PAGE),
        total=view.total,
        first_unread_post_id=view.first_unread_post_id,
        rights=RightsOut(**forum.topic_rights(v, topic, category).__dict__),
    )


class TopicPatch(BaseModel):
    title: str | None = Field(default=None, max_length=MAX_TITLE + SLACK)
    # Send null to remove the link.
    link: LinkIn | None = None
    pinned: bool | None = None
    locked: bool | None = None
    category_id: int | None = None


@router.patch("/topics/{topic_id}", response_model=TopicRowOut, dependencies=Enabled)
def patch_topic(topic_id: int, body: TopicPatch, db: Db, v: ForumViewer) -> TopicRowOut:
    topic = forum.get_topic(db, v, topic_id, lock=True)
    fields = body.model_dump(exclude_unset=True)
    # null only clears the link; other nulls mean "unchanged".
    fields = {k: x for k, x in fields.items() if x is not None or k == "link"}
    before = _moderation_state(db, topic)
    topic = forum.update_topic(db, v, topic, **fields)
    diff = activity.changes(before, _moderation_state(db, topic))
    if diff.keys() & {"pinned", "locked", "category"} or (diff and topic.author_id != v.id):
        activity.record(
            db, _moderator(db, v), "forum.topic_moderated", _topic_target(topic), changes=diff
        )
    return _row(db, v, topic)


def _moderation_state(db: Db, topic: ForumTopic) -> dict:
    category = db.get(ForumCategory, topic.category_id)
    return {
        "title": topic.title,
        "pinned": topic.pinned,
        "locked": topic.locked,
        "category": category.name if category else None,
    }


def _row(db: Db, v: Viewer, topic: ForumTopic) -> TopicRowOut:
    return row_out(forum.topic_page(db, v, topic, page=1).row)


@router.post("/topics/{topic_id}/publish", response_model=TopicRowOut, dependencies=Enabled)
def publish(topic_id: int, db: Db, v: ForumViewer) -> TopicRowOut:
    topic = forum.publish_draft(db, v, forum.get_topic(db, v, topic_id, lock=True))
    return _row(db, v, topic)


@router.delete("/topics/{topic_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled)
def delete_topic(topic_id: int, db: Db, v: ForumViewer) -> None:
    topic = forum.get_topic(db, v, topic_id, lock=True)
    target = _topic_target(topic)
    others = topic.author_id != v.id
    forum.delete_topic(db, v, topic)
    if others:
        activity.record(db, _moderator(db, v), "forum.topic_deleted", target)


# ---------------------------------------------------------------- posts


class PostIn(BaseModel):
    body: str = Field(max_length=MAX_BODY + SLACK)


class PostSavedOut(BaseModel):
    id: int
    topic_id: int
    # The page the post is on, to land there.
    page: int


@router.post(
    "/topics/{topic_id}/posts",
    response_model=PostSavedOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=Enabled,
)
def post_reply(topic_id: int, body: PostIn, db: Db, v: ForumViewer) -> PostSavedOut:
    topic = forum.get_topic(db, v, topic_id, lock=True)
    post = forum.reply(db, v, topic, body.body)
    return _post_saved(db, v, topic, post.id)


def _post_saved(db: Db, v: Viewer, topic: ForumTopic, post_id: int) -> PostSavedOut:
    return PostSavedOut(
        id=post_id, topic_id=topic.id, page=forum.topic_page(db, v, topic, post_id=post_id).page
    )


@router.patch("/posts/{post_id}", response_model=PostSavedOut, dependencies=Enabled)
def patch_post(post_id: int, body: PostIn, db: Db, v: ForumViewer) -> PostSavedOut:
    post, topic = forum.get_post(db, v, post_id)
    forum.edit_post(db, v, topic, post, body.body)
    if post.author_id != v.id:
        activity.record(
            db,
            _moderator(db, v),
            "forum.post_edited",
            _topic_target(topic),
            post=post.id,
            changes={"body": None},
        )
    return _post_saved(db, v, topic, post.id)


@router.post("/posts/{post_id}/remove", response_model=PostSavedOut, dependencies=Enabled)
def remove_post(post_id: int, db: Db, v: ForumViewer) -> PostSavedOut:
    post, topic = forum.get_post(db, v, post_id)
    forum.remove_post(db, v, topic, post)
    if post.author_id != v.id:
        activity.record(
            db, _moderator(db, v), "forum.post_removed", _topic_target(topic), post=post.id
        )
    return _post_saved(db, v, topic, post.id)


@router.post("/posts/{post_id}/restore", response_model=PostSavedOut, dependencies=Enabled)
def restore_post(post_id: int, db: Db, v: ForumViewer) -> PostSavedOut:
    post, topic = forum.get_post(db, v, post_id)
    forum.restore_post(db, v, post)
    activity.record(
        db, _moderator(db, v), "forum.post_restored", _topic_target(topic), post=post.id
    )
    return _post_saved(db, v, topic, post.id)


# ---------------------------------------------------------------- reading


class ReadIn(BaseModel):
    post_id: int


class ReadAllIn(BaseModel):
    category_id: int | None = None


class UnreadOut(BaseModel):
    unread: int


@router.post("/topics/{topic_id}/read", response_model=UnreadOut, dependencies=Enabled)
def post_read(topic_id: int, body: ReadIn, db: Db, v: ForumViewer) -> UnreadOut:
    forum.mark_read(db, v, forum.get_topic(db, v, topic_id), body.post_id)
    return UnreadOut(unread=forum.unread_count(db, v))


@router.post("/read-all", response_model=UnreadOut, dependencies=Enabled)
def post_read_all(body: ReadAllIn, db: Db, v: ForumViewer) -> UnreadOut:
    category = forum.get_category(db, v, body.category_id) if body.category_id else None
    forum.mark_all_read(db, v, category)
    # A new baseline counts from the next request; re-read it for this answer.
    return UnreadOut(unread=forum.unread_count(db, forum.viewer(db, v.user)))


# ---------------------------------------------------------------- search, News, preview


class HitOut(BaseModel):
    post_id: int
    topic_id: int
    topic_title: str
    category_name: str
    category_slug: str
    author: str | None
    created_at: datetime
    # Escaped text with <mark> around the matches.
    snippet_html: str


class SearchOut(BaseModel):
    results: list[HitOut]
    page: int
    pages: int
    total: int


@router.get("/search", response_model=SearchOut, dependencies=Enabled)
def get_search(
    db: Db,
    v: ForumViewer,
    q: str = Query(default="", max_length=MAX_QUERY),
    page: int = Query(default=1, ge=1),
) -> SearchOut:
    hits, total = forum.search(db, v, q, page)
    return SearchOut(
        results=[HitOut(**h.__dict__) for h in hits],
        page=page,
        pages=forum.pages(total, RESULTS_PER_PAGE),
        total=total,
    )


class NewsItemOut(BaseModel):
    topic_id: int
    title: str
    category: CategoryRef
    author: str | None
    published_at: datetime | None
    excerpt_html: str


class NewsOut(BaseModel):
    items: list[NewsItemOut]


@router.get("/news", response_model=NewsOut, dependencies=Enabled)
def get_news(db: Db, v: ForumViewer) -> NewsOut:
    return NewsOut(
        items=[
            NewsItemOut(
                topic_id=n.topic.id,
                title=n.topic.title,
                category=CategoryRef(id=n.category.id, name=n.category.name, slug=n.category.slug),
                author=n.author,
                published_at=n.topic.published_at,
                excerpt_html=n.excerpt_html,
            )
            for n in forum.news(db, v)
        ]
    )


@router.post(
    "/news/{topic_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled
)
def dismiss_news(topic_id: int, db: Db, v: ForumViewer) -> None:
    forum.dismiss_news(db, v, forum.get_topic(db, v, topic_id))


class PreviewIn(BaseModel):
    text: str = Field(max_length=MAX_BODY + SLACK)


class PreviewOut(BaseModel):
    html: str


@router.post("/preview", response_model=PreviewOut, dependencies=Enabled)
def preview(body: PreviewIn, _user: CurrentUser) -> PreviewOut:
    return PreviewOut(html=render(body.text))
