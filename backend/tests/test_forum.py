"""Forum module (docs/scope/forum.md)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from enc0re.forum import POSTS_PER_PAGE
from enc0re.models import OutboxEvent, User
from tests.conftest import login, make_user
from tests.test_api_tokens import catalog  # noqa: F401
from tests.test_tools import switch


@pytest.fixture
def boss(client, db):
    make_user(db, "boss", role="manager")
    make_user(db, "ann")
    make_user(db, "bob")
    make_user(db, "mod")
    login(client, "boss")
    r = client.patch("/api/forum/settings", json={"enabled": True})
    assert r.status_code == 200 and r.json() == {"enabled": True}
    r = client.post(
        "/api/labels", json={"name": "Moderators", "color": "#336699", "forum_moderator": True}
    )
    assert r.status_code == 201, r.text
    label_id = r.json()["id"]
    mod_id = db.scalar(select(User.id).where(User.username == "mod"))
    r = client.put(f"/api/members/{mod_id}/labels", json={"label_ids": [label_id]})
    assert r.status_code in (200, 204), r.text
    return client


def category(client, name="General", **over) -> dict:
    r = client.post("/api/forum/categories", json={"name": name, **over})
    assert r.status_code == 201, r.text
    return r.json()


def topic(client, slug="general", title="Hello", body="First post.", **over) -> dict:
    r = client.post(
        f"/api/forum/categories/{slug}/topics", json={"title": title, "body": body, **over}
    )
    assert r.status_code == 201, r.text
    return r.json()


def reply(client, topic_id, body="A reply.") -> dict:
    r = client.post(f"/api/forum/topics/{topic_id}/posts", json={"body": body})
    assert r.status_code == 201, r.text
    return r.json()


def session(client) -> dict:
    return client.get("/api/session").json()


def categories(client) -> dict:
    r = client.get("/api/forum/categories")
    assert r.status_code == 200, r.text
    return r.json()


def topics(client, slug="general") -> list[dict]:
    r = client.get(f"/api/forum/categories/{slug}/topics")
    assert r.status_code == 200, r.text
    return r.json()["topics"]


def backdate(db, user: str) -> None:
    """Members created in the test start "now"; move their join earlier so
    posts made afterwards in the same test count as new."""
    db.execute(
        update(User)
        .where(User.username == user)
        .values(created_at=User.created_at - timedelta(days=1))
    )
    db.commit()


# ---------------------------------------------------------------- module


def test_module_off_hides_everything_but_settings(client, db):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    assert session(client)["forum_enabled"] is False
    for method, path in [
        ("get", "/api/forum/categories"),
        ("post", "/api/forum/categories"),
        ("get", "/api/forum/categories/general/topics"),
        ("get", "/api/forum/topics/1"),
        ("get", "/api/forum/search?q=x"),
        ("get", "/api/forum/news"),
        ("post", "/api/forum/preview"),
    ]:
        r = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 404 and r.json()["detail"]["code"] == "module_disabled", path
    assert client.get("/api/forum/settings").json() == {"enabled": False}


def test_module_off_keeps_data(boss):
    category(boss)
    topic(boss)
    boss.patch("/api/forum/settings", json={"enabled": False})
    assert boss.get("/api/forum/categories").status_code == 404
    boss.patch("/api/forum/settings", json={"enabled": True})
    assert [t["title"] for t in topics(boss)] == ["Hello"]
    assert session(boss)["forum_enabled"] is True


def test_settings_and_categories_are_managers_only(boss):
    switch(boss, "ann")
    assert boss.get("/api/forum/settings").status_code == 403
    assert boss.patch("/api/forum/settings", json={"enabled": False}).status_code == 403
    assert boss.post("/api/forum/categories", json={"name": "X"}).status_code == 403
    switch(boss, "mod")
    assert boss.post("/api/forum/categories", json={"name": "X"}).status_code == 403


def test_anonymous_gets_401(boss):
    boss.cookies.clear()
    assert boss.get("/api/forum/categories").status_code == 401


# ---------------------------------------------------------------- categories


def test_category_validation_slugs_and_order(boss):
    a = category(boss, "Encoding Help", description="Ask here.")
    assert a["slug"] == "encoding-help"
    r = boss.post("/api/forum/categories", json={"name": "encoding help"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "name_taken"
    assert boss.post("/api/forum/categories", json={"name": "  "}).status_code == 422
    assert boss.post("/api/forum/categories", json={"name": "x" * 61}).status_code == 422
    b = category(boss, "News", topic_policy="moderators", replies_enabled=False, is_news=True)
    r = boss.patch(f"/api/forum/categories/{a['id']}", json={"name": "Help!"})
    assert r.json()["slug"] == "help"
    r = boss.put("/api/forum/categories/order", json={"ids": [b["id"], a["id"]]})
    assert r.status_code == 204
    assert [c["name"] for c in categories(boss)["categories"]] == ["News", "Help!"]
    assert boss.put("/api/forum/categories/order", json={"ids": [a["id"]]}).status_code == 422
    assert category(boss, "New")["slug"] == "new-2"


def test_category_with_topics_cannot_be_deleted(boss):
    a = category(boss)
    t = topic(boss)
    r = boss.delete(f"/api/forum/categories/{a['id']}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "category_not_empty"
    assert boss.delete(f"/api/forum/topics/{t['id']}").status_code == 204
    assert boss.delete(f"/api/forum/categories/{a['id']}").status_code == 204


# ---------------------------------------------------------------- permissions


def test_members_cannot_moderate(boss):
    category(boss)
    category(boss, "Elsewhere")
    switch(boss, "ann")
    t = topic(boss)
    tid = t["id"]
    for body in ({"pinned": True}, {"locked": True}, {"category_id": 2}):
        r = boss.patch(f"/api/forum/topics/{tid}", json=body)
        assert r.status_code == 403, body
    reply(boss, tid)
    # The author can't delete a topic once it has replies.
    assert boss.delete(f"/api/forum/topics/{tid}").status_code == 403


def test_moderator_rights_come_from_the_label(boss, db):
    category(boss)
    category(boss, "Elsewhere")
    switch(boss, "ann")
    tid = topic(boss)["id"]
    switch(boss, "mod")
    assert session(boss)["forum_moderator"] is True
    r = boss.patch(f"/api/forum/topics/{tid}", json={"pinned": True, "locked": True})
    assert r.status_code == 200 and r.json()["pinned"] and r.json()["locked"]
    r = boss.patch(f"/api/forum/topics/{tid}", json={"category_id": 2})
    assert r.json()["category"]["slug"] == "elsewhere"
    # Removing the label takes the rights away.
    switch(boss, "boss")
    mod_id = db.scalar(select(User.id).where(User.username == "mod"))
    boss.put(f"/api/members/{mod_id}/labels", json={"label_ids": []})
    switch(boss, "mod")
    assert session(boss)["forum_moderator"] is False
    assert boss.patch(f"/api/forum/topics/{tid}", json={"pinned": False}).status_code == 403


def test_moderators_only_category(boss):
    category(boss, "News", topic_policy="moderators")
    switch(boss, "ann")
    r = boss.post("/api/forum/categories/news/topics", json={"title": "Hi", "body": "x"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_allowed"
    assert categories(boss)["categories"][0]["can_start"] is False
    switch(boss, "mod")
    topic(boss, "news")


def test_locked_topic_and_replies_off(boss):
    category(boss)
    category(boss, "News", replies_enabled=False)
    switch(boss, "ann")
    tid = topic(boss)["id"]
    switch(boss, "mod")
    boss.patch(f"/api/forum/topics/{tid}", json={"locked": True})
    nid = topic(boss, "news")["id"]
    switch(boss, "bob")
    r = boss.post(f"/api/forum/topics/{tid}/posts", json={"body": "x"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "topic_locked"
    r = boss.post(f"/api/forum/topics/{nid}/posts", json={"body": "x"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "replies_disabled"
    assert boss.get(f"/api/forum/topics/{tid}").json()["rights"]["reply"] is False
    # The author can't edit in a locked topic; a moderator can still reply.
    switch(boss, "ann")
    first = boss.get(f"/api/forum/topics/{tid}").json()["posts"][0]
    assert first["can_edit"] is False
    r = boss.patch(f"/api/forum/posts/{first['id']}", json={"body": "changed"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "topic_locked"
    switch(boss, "mod")
    reply(boss, tid, "Locked for a reason.")


def test_editing_someone_elses_post(boss):
    category(boss)
    switch(boss, "ann")
    tid = topic(boss)["id"]
    post_id = reply(boss, tid, "mine")["id"]
    r = boss.patch(f"/api/forum/posts/{post_id}", json={"body": "mine, edited"})
    assert r.status_code == 200
    switch(boss, "bob")
    assert boss.patch(f"/api/forum/posts/{post_id}", json={"body": "x"}).status_code == 403
    r = boss.patch(f"/api/forum/topics/{tid}", json={"title": "Mine now"})
    assert r.status_code == 403
    switch(boss, "mod")
    assert boss.patch(f"/api/forum/posts/{post_id}", json={"body": "tidied"}).status_code == 200
    post = boss.get(f"/api/forum/topics/{tid}").json()["posts"][1]
    assert post["body"] == "tidied" and post["edited_by"] == "mod"


# ---------------------------------------------------------------- staff room


def test_staff_room_is_invisible_to_members(boss, catalog):  # noqa: F811
    category(boss)
    category(boss, "Staff", visibility="moderators", is_news=True)
    link = {"media_type": "movie", "tmdb_id": 100}
    staff = topic(boss, "staff", title="Secret plans", body="needle", link=link)
    public = topic(boss, title="Open", body="hay")
    switch(boss, "ann")
    assert [c["slug"] for c in categories(boss)["categories"]] == ["general"]
    for path in [
        "/api/forum/categories/staff/topics",
        f"/api/forum/topics/{staff['id']}",
    ]:
        assert boss.get(path).status_code == 404, path
    r = boss.post("/api/forum/categories/staff/topics", json={"title": "x", "body": "x"})
    assert r.status_code == 404
    assert (
        boss.post(f"/api/forum/topics/{staff['id']}/posts", json={"body": "x"}).status_code == 404
    )
    assert boss.patch(f"/api/forum/posts/{staff['post_id']}", json={"body": "x"}).status_code == 404
    assert boss.get("/api/forum/search", params={"q": "needle"}).json()["total"] == 0
    assert boss.get("/api/forum/titles/movie/100").json()["topics"] == []
    assert boss.get("/api/forum/news").json()["items"] == []
    assert session(boss)["forum_unread"] == 1  # only "Open"
    # Moving a topic there hides it the same way.
    switch(boss, "mod")
    assert boss.get("/api/forum/search", params={"q": "needle"}).json()["total"] == 1
    boss.patch(f"/api/forum/topics/{public['id']}", json={"category_id": 2})
    switch(boss, "ann")
    assert boss.get(f"/api/forum/topics/{public['id']}").status_code == 404


# ---------------------------------------------------------------- drafts


def test_drafts_stay_private_until_published(boss, db, catalog):  # noqa: F811
    backdate(db, "ann")
    category(boss, "News", topic_policy="moderators", is_news=True)
    switch(boss, "mod")
    link = {"media_type": "tv", "tmdb_id": 100, "season": 2}
    draft = topic(boss, "news", title="Draft news", body="needle", draft=True, link=link)
    assert draft["state"] == "draft"
    assert db.scalar(select(OutboxEvent.id)) is None  # a draft sends nothing
    switch(boss, "ann")
    assert topics(boss, "news") == []
    assert boss.get(f"/api/forum/topics/{draft['id']}").status_code == 404
    assert boss.get("/api/forum/search", params={"q": "needle"}).json()["total"] == 0
    assert boss.get("/api/forum/titles/tv/100").json()["topics"] == []
    assert boss.get("/api/forum/news").json()["items"] == []
    assert session(boss)["forum_unread"] == 0
    assert categories(boss)["categories"][0]["topic_count"] == 0
    assert boss.post(f"/api/forum/topics/{draft['id']}/publish").status_code == 404
    # Other moderators see it; nobody can reply to a draft.
    switch(boss, "boss")
    assert topics(boss, "news")[0]["state"] == "draft"
    r = boss.post(f"/api/forum/topics/{draft['id']}/posts", json={"body": "x"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "topic_draft"
    switch(boss, "mod")
    r = boss.post(f"/api/forum/topics/{draft['id']}/publish")
    assert r.status_code == 200 and r.json()["state"] == "published"
    r = boss.post(f"/api/forum/topics/{draft['id']}/publish")
    assert r.status_code == 409
    switch(boss, "ann")
    assert [t["title"] for t in topics(boss, "news")] == ["Draft news"]
    assert boss.get("/api/forum/search", params={"q": "needle"}).json()["total"] == 1
    assert [t["link"]["season"] for t in boss.get("/api/forum/titles/tv/100").json()["topics"]] == [
        2
    ]
    assert session(boss)["forum_unread"] == 1
    # Publishing sends forum.topic_published once (G12).
    (event,) = db.scalars(select(OutboxEvent)).all()
    assert event.type == "forum.topic_published"
    assert event.payload["topic"]["id"] == draft["id"]
    assert event.payload["topic"]["author"] == "mod"


def test_member_draft_and_own_delete(boss):
    category(boss)
    switch(boss, "ann")
    draft = topic(boss, draft=True)
    assert topics(boss)[0]["state"] == "draft"
    assert boss.get(f"/api/forum/topics/{draft['id']}").json()["rights"]["publish"] is True
    switch(boss, "bob")
    assert topics(boss) == []
    switch(boss, "ann")
    assert boss.delete(f"/api/forum/topics/{draft['id']}").status_code == 204


# ---------------------------------------------------------------- posts


def test_remove_and_restore(boss):
    category(boss)
    switch(boss, "ann")
    t = topic(boss)
    switch(boss, "bob")
    post_id = reply(boss, t["id"], "unique-word")["id"]
    r = boss.post(f"/api/forum/posts/{t['post_id']}/remove")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "first_post"
    switch(boss, "ann")
    assert boss.post(f"/api/forum/posts/{post_id}/remove").status_code == 403
    switch(boss, "mod")
    assert boss.post(f"/api/forum/posts/{post_id}/remove").status_code == 200
    switch(boss, "ann")
    post = boss.get(f"/api/forum/topics/{t['id']}").json()["posts"][1]
    assert post["removed"] and post["body"] == "" and post["body_html"] == ""
    assert post["removed_by"] == "mod"
    assert boss.get("/api/forum/search", params={"q": "unique-word"}).json()["total"] == 0
    switch(boss, "bob")
    assert boss.post(f"/api/forum/posts/{post_id}/restore").status_code == 403
    switch(boss, "mod")
    post = boss.get(f"/api/forum/topics/{t['id']}").json()["posts"][1]
    assert post["body"] == "unique-word" and post["can_restore"]
    assert boss.post(f"/api/forum/posts/{post_id}/restore").status_code == 200
    assert boss.get("/api/forum/search", params={"q": "unique-word"}).json()["total"] == 1


def test_author_removes_own_reply(boss):
    category(boss)
    tid = topic(boss)["id"]
    switch(boss, "ann")
    post_id = reply(boss, tid)["id"]
    assert boss.post(f"/api/forum/posts/{post_id}/remove").status_code == 200
    post = boss.get(f"/api/forum/topics/{tid}").json()["posts"][1]
    assert post["removed_by"] == "ann" and post["can_restore"] is False


def test_validation(boss, catalog):  # noqa: F811
    category(boss)
    path = "/api/forum/categories/general/topics"
    assert boss.post(path, json={"title": " ", "body": "x"}).status_code == 422
    assert boss.post(path, json={"title": "x" * 151, "body": "x"}).status_code == 422
    assert boss.post(path, json={"title": "x", "body": ""}).status_code == 422
    assert boss.post(path, json={"title": "x", "body": "x" * 20_001}).status_code == 422
    for link in (
        {"media_type": "movie", "tmdb_id": 999},
        {"media_type": "movie", "tmdb_id": 100, "season": 1},
        {"media_type": "tv", "tmdb_id": 100, "season": 10_000},
    ):
        assert boss.post(path, json={"title": "x", "body": "x", "link": link}).status_code == 422
    tid = topic(boss, link={"media_type": "movie", "tmdb_id": 100})["id"]
    row = topics(boss)[0]
    assert row["link"] == {
        "media_type": "movie",
        "tmdb_id": 100,
        "season": None,
        "title": "The Movie",
        "year": None,
    }
    r = boss.patch(f"/api/forum/topics/{tid}", json={"link": None})
    assert r.status_code == 200 and r.json()["link"] is None


def test_markdown_is_cleaned(boss):
    category(boss)
    body = "<script>alert(1)</script>\n\n[x](javascript:alert(1)) [ok](https://example.org)"
    tid = topic(boss, body=body)["id"]
    html = boss.get(f"/api/forum/topics/{tid}").json()["posts"][0]["body_html"]
    assert "<script" not in html and 'href="javascript' not in html
    assert 'rel="noopener noreferrer nofollow"' in html


# ---------------------------------------------------------------- lists and pages


def test_pinned_first_then_last_activity(boss):
    category(boss)
    first = topic(boss, title="First")["id"]
    topic(boss, title="Second")
    third = topic(boss, title="Third")["id"]
    assert [t["title"] for t in topics(boss)] == ["Third", "Second", "First"]
    reply(boss, first)
    assert [t["title"] for t in topics(boss)] == ["First", "Third", "Second"]
    boss.patch(f"/api/forum/topics/{third}", json={"pinned": True})
    assert [t["title"] for t in topics(boss)] == ["Third", "First", "Second"]
    row = topics(boss)[1]
    assert row["reply_count"] == 1 and row["last_author"] == "boss"


def test_post_lands_on_its_page(boss):
    category(boss)
    tid = topic(boss)["id"]
    ids = [reply(boss, tid, f"r{n}")["id"] for n in range(POSTS_PER_PAGE + 2)]
    r = boss.get(f"/api/forum/topics/{tid}", params={"post": ids[-1]}).json()
    assert r["page"] == 2 and r["pages"] == 2 and r["total"] == POSTS_PER_PAGE + 3
    assert r["posts"][-1]["id"] == ids[-1]
    assert reply(boss, tid)["page"] == 2
    r = boss.get(f"/api/forum/topics/{tid}", params={"post": ids[0]}).json()
    assert r["page"] == 1
    assert boss.get(f"/api/forum/topics/{tid}", params={"post": 99_999}).status_code == 404


# ---------------------------------------------------------------- unread


def test_unread_tracking(boss, db):
    backdate(db, "ann")
    category(boss)
    category(boss, "Other")
    tid = topic(boss)["id"]
    topic(boss, "other")
    switch(boss, "ann")
    assert session(boss)["forum_unread"] == 2
    assert topics(boss)[0]["unread"] is True
    assert categories(boss)["categories"][0]["unread"] == 1
    page = boss.get(f"/api/forum/topics/{tid}", params={"unread": True}).json()
    assert page["first_unread_post_id"] == page["posts"][0]["id"]
    r = boss.post(f"/api/forum/topics/{tid}/read", json={"post_id": page["posts"][-1]["id"]})
    assert r.json() == {"unread": 1}
    assert topics(boss)[0]["unread"] is False
    # A new reply makes it new again, and lands on that reply.
    switch(boss, "bob")
    new_id = reply(boss, tid)["id"]
    switch(boss, "ann")
    assert topics(boss)[0]["unread"] is True
    page = boss.get(f"/api/forum/topics/{tid}", params={"unread": True}).json()
    assert page["first_unread_post_id"] == new_id
    # Your own posts never make a topic new to you.
    reply(boss, tid)
    assert topics(boss)[0]["unread"] is False
    # Per category, then everything.
    r = boss.post("/api/forum/read-all", json={"category_id": 2})
    assert r.json() == {"unread": 0}
    switch(boss, "bob")
    reply(boss, tid)
    switch(boss, "ann")
    assert session(boss)["forum_unread"] == 1
    assert boss.post("/api/forum/read-all", json={}).json() == {"unread": 0}
    assert session(boss)["forum_unread"] == 0


def test_new_member_starts_read(boss, db):
    category(boss)
    topic(boss)
    db.rollback()  # a fresh transaction, so the join time is now
    make_user(db, "newbie")
    switch(boss, "newbie")
    assert session(boss)["forum_unread"] == 0
    assert topics(boss)[0]["unread"] is False


def test_read_checks_the_post_belongs(boss):
    category(boss)
    a = topic(boss)
    b = topic(boss, title="B")
    r = boss.post(f"/api/forum/topics/{a['id']}/read", json={"post_id": b["post_id"]})
    assert r.status_code == 404


# ---------------------------------------------------------------- search, News


def test_search(boss):
    category(boss)
    t = topic(boss, title="Grain retention", body="Use a <b>slower</b> preset.")
    reply(boss, t["id"], "Deband before resizing.")
    r = boss.get("/api/forum/search", params={"q": "grain"}).json()
    assert r["total"] == 1 and r["results"][0]["post_id"] == t["post_id"]
    r = boss.get("/api/forum/search", params={"q": "slower"}).json()
    snippet = r["results"][0]["snippet_html"]
    # ts_headline drops tags; the rest is escaped.
    assert "<mark>slower</mark>" in snippet and "<b>" not in snippet
    r = boss.get("/api/forum/search", params={"q": "deband"}).json()
    assert r["results"][0]["topic_title"] == "Grain retention"
    assert boss.get("/api/forum/search", params={"q": " "}).json()["total"] == 0


def test_news(boss):
    category(boss, "News", topic_policy="moderators", is_news=True)
    category(boss)
    ids = [
        topic(boss, "news", title=f"News {n}", body=f"Lead {n}.\n\nMore text.")["id"]
        for n in range(4)
    ]
    topic(boss, title="Not news")
    switch(boss, "ann")
    items = boss.get("/api/forum/news").json()["items"]
    assert [i["title"] for i in items] == ["News 3", "News 2", "News 1"]
    assert items[0]["excerpt_html"] == "<p>Lead 3.</p>\n"
    assert boss.post(f"/api/forum/news/{ids[3]}/dismiss").status_code == 204
    # Dismissing doesn't pull an older one up.
    assert [i["title"] for i in boss.get("/api/forum/news").json()["items"]] == [
        "News 2",
        "News 1",
    ]
    switch(boss, "bob")
    assert len(boss.get("/api/forum/news").json()["items"]) == 3


def test_preview_any_member(boss):
    switch(boss, "ann")
    r = boss.post("/api/forum/preview", json={"text": "**hi**"})
    assert r.status_code == 200 and "<strong>hi</strong>" in r.json()["html"]


# ---------------------------------------------------------------- events (G12)


def test_publishing_sends_forum_topic_published(boss, db):
    import json
    import re
    import sys

    from tests.test_claim_events import _same_shape
    from tests.test_tools import ROOT

    news = category(boss, "News", topic_policy="moderators", is_news=True, announce=True)
    assert news["announce"] is True
    category(boss, "Staff", visibility="moderators")
    t = topic(boss, "news", title="Site update", body="**New** rules.")
    (event,) = db.scalars(select(OutboxEvent)).all()
    p = event.payload
    assert event.type == "forum.topic_published" and event.claim_id is None
    assert set(p) == {"event_id", "type", "version", "occurred_at", "category", "topic"}
    assert p["category"] == {
        "id": news["id"],
        "name": "News",
        "slug": "news",
        "visibility": "members",
        "news": True,
        "announce": True,
    }
    assert p["topic"]["id"] == t["id"] and p["topic"]["title"] == "Site update"
    assert p["topic"]["path"] == f"/forum/news/{t['id']}"
    assert p["topic"]["author"] == "boss" and p["topic"]["body"] == "**New** rules."
    assert p["topic"]["published_at"] == p["occurred_at"]

    # Replies, edits, moves, pins and locks send nothing.
    reply(boss, t["id"])
    first = boss.get(f"/api/forum/topics/{t['id']}").json()["posts"][0]["id"]
    assert boss.patch(f"/api/forum/posts/{first}", json={"body": "x"}).status_code == 200
    r = boss.patch(f"/api/forum/topics/{t['id']}", json={"pinned": True, "locked": True})
    assert r.status_code == 200, r.text
    assert len(db.scalars(select(OutboxEvent)).all()) == 1

    # A staff-room topic says so, and a category without Announce says that.
    topic(boss, "staff", title="Staff only")
    (staff,) = [
        e.payload
        for e in db.scalars(select(OutboxEvent))
        if e.payload["topic"]["title"] == "Staff only"
    ]
    assert staff["category"]["visibility"] == "moderators"
    assert staff["category"]["announce"] is False

    doc = (ROOT / "docs/contracts/completion-event.md").read_text("utf-8")
    examples = {
        (ex := json.loads(block))["type"]: ex
        for block in re.findall(r"```json\n(.*?)```", doc, re.S)
    }
    sys.path.insert(0, str(ROOT / "adapters" / "testkit" / "src"))
    from enc0re_testkit import sample_event

    assert _same_shape(p, examples["forum.topic_published"])
    assert _same_shape(p, sample_event(event_type="forum.topic_published"))


def test_category_announce_flag(boss):
    c = category(boss)
    assert c["announce"] is False
    r = boss.patch(f"/api/forum/categories/{c['id']}", json={"announce": True})
    assert r.status_code == 200 and r.json()["announce"] is True
    assert categories(boss)["categories"][0]["announce"] is True


def test_only_subscribers_get_forum_topic_published(boss):
    from enc0re import events
    from enc0re.worker.main import run_once

    claims_only: list[dict] = []
    announcer: list[dict] = []
    events.register_consumer("claims-only", claims_only.append)
    events.register_consumer("announcer", announcer.append, events=["forum.topic_published"])
    try:
        run_once()
        category(boss)
        topic(boss)
        run_once()
        assert claims_only == []
        assert [e["type"] for e in announcer] == ["forum.topic_published"]
    finally:
        events.unregister_consumer("claims-only")
        events.unregister_consumer("announcer")
