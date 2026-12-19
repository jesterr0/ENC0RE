"""Forum (from backend/tests/test_forum.py): settings, categories, topics,
drafts, posts, moderation, unread marks, search, News and the
forum.topic_published event."""

import re
from contextlib import contextmanager

import pytest

from conftest import answer, eventually, login, make_user, set_setting


@contextmanager
def as_user(client, name):
    with client.browser(same_address=False) as b:
        login(b, name)
        yield b


def activity(db):
    """Post ids in the details depend on earlier tests: shown as set or not."""
    return [[a, t, l, {k: ("<post>" if k == "post" else v) for k, v in d.items()}] for a, t, l, d in db.execute(
        "SELECT action, target_type, target_label, details FROM activity_entry"
        " WHERE action LIKE 'forum.%%' OR action = 'settings.forum' ORDER BY id")]


def ids(db, table, column, value):
    assert eventually(lambda: db.execute(f"SELECT id FROM {table} WHERE {column} = %s", (value,)).fetchone())
    return db.execute(f"SELECT id FROM {table} WHERE {column} = %s", (value,)).fetchone()[0]


@pytest.fixture
def people(db):
    out = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("bob", "member"), ("mod", "member"), ("boss", "manager"), ("root", "admin")]}
    db.execute("INSERT INTO member_label (slug, name, color, position, forum_moderator)"
               " VALUES ('fm', 'FM', '#aabbcc', 1, true)")
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label",
               (out["mod"],))
    # Joined long ago: every post counts as new to them.
    db.execute("UPDATE app_user SET created_at = now() - interval '30 days'")
    return out


def test_disabled_and_settings(client, db, people, snapshot):
    for method, path in [("get", "/api/forum/categories"), ("post", "/api/forum/categories"),
                         ("get", "/api/forum/topics/1"), ("get", "/api/forum/search"),
                         ("post", "/api/forum/preview"), ("post", "/api/forum/read-all")]:
        snapshot(f"anonymous {method} {path}", answer(client.request(method.upper(), path)))
    login(client, "ann")
    snapshot("member settings", answer(client.get("/api/forum/settings")))
    with as_user(client, "boss") as boss:
        snapshot("manager settings", answer(boss.get("/api/forum/settings")))
        snapshot("manager patch", answer(boss.patch("/api/forum/settings", json={"enabled": True})))
    with as_user(client, "root") as root:
        snapshot("bad", answer(root.patch("/api/forum/settings", json={"enabled": "x"})))
        snapshot("enable", answer(root.patch("/api/forum/settings", json={"enabled": 1})))
    assert eventually(lambda: len(activity(db)) == 1)
    snapshot("activity", activity(db))


@pytest.fixture
def on(db, people):
    set_setting(db, "forum.enabled", True)
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title, release_date) VALUES"
               " ('movie', 10, 'Film', '1999-05-01'), ('tv', 20, 'Show', NULL)")
    return people


def test_categories(client, db, on, snapshot):
    login(client, "boss")
    for label, body in {
        "missing": {},
        "types": {"name": 1, "description": None, "topic_policy": "all", "visibility": None, "is_news": "x"},
        "blank": {"name": "  "},
        "long name": {"name": "n" * 61},
        "long description": {"name": "ok", "description": "d" * 301},
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/forum/categories", json=body)))
    snapshot("create", answer(client.post("/api/forum/categories", json={"name": " Général Talk! "})))
    snapshot("create staff", answer(client.post("/api/forum/categories", json={
        "name": "Staff", "visibility": "moderators", "description": " private "})))
    snapshot("create news", answer(client.post("/api/forum/categories", json={
        "name": "News", "topic_policy": "moderators", "is_news": True, "announce": True, "replies_enabled": False})))
    snapshot("create reserved", answer(client.post("/api/forum/categories", json={"name": "Search"})))
    snapshot("create same slug", answer(client.post("/api/forum/categories", json={"name": "General talk"})))
    snapshot("create taken", answer(client.post("/api/forum/categories", json={"name": "staff"})))
    snapshot("create symbols", answer(client.post("/api/forum/categories", json={"name": "日本"})))
    gen = ids(db, "forum_category", "name", "Général Talk!")
    snapshot("patch missing", answer(client.patch("/api/forum/categories/999999", json={})))
    snapshot("patch bad", answer(client.patch("/api/forum/categories/x", json={"visibility": "all"})))
    snapshot("patch", answer(client.patch(f"/api/forum/categories/{gen}", json={
        "name": "Chat", "description": "talk", "replies_enabled": False, "is_news": None})))
    snapshot("patch same", answer(client.patch(f"/api/forum/categories/{gen}", json={"name": "Chat"})))
    all_ids = [r[0] for r in db.execute("SELECT id FROM forum_category ORDER BY id")]
    snapshot("order bad", answer(client.put("/api/forum/categories/order", json={"ids": all_ids[:1]})))
    snapshot("order", answer(client.put("/api/forum/categories/order", json={"ids": all_ids[::-1]})))
    snapshot("list", answer(client.get("/api/forum/categories")))
    with as_user(client, "ann") as ann:
        snapshot("member list", answer(ann.get("/api/forum/categories")))
        snapshot("member creates", answer(ann.post("/api/forum/categories", json={"name": "x"})))
    snapshot("delete", answer(client.delete(f"/api/forum/categories/{all_ids[-1]}")))
    snapshot("delete missing", answer(client.delete(f"/api/forum/categories/{all_ids[-1]}")))
    snapshot("activity", activity(db))


def test_topics_and_posts(client, db, on, snapshot):
    with as_user(client, "boss") as boss:
        for name, extra in [("General", {}), ("Staff", {"visibility": "moderators"}),
                            ("News", {"topic_policy": "moderators", "is_news": True, "announce": True}),
                            ("Quiet", {"replies_enabled": False})]:
            assert boss.post("/api/forum/categories", json={"name": name, **extra}).status_code == 201
    assert eventually(lambda: db.execute("SELECT count(*) FROM forum_category").fetchone()[0] == 4)
    login(client, "ann")
    for label, body in {
        "missing": {},
        "types": {"title": 1, "body": None, "draft": "x", "link": {"media_type": "book"}},
        "link not object": {"title": "t", "body": "b", "link": 5},
        "blank title": {"title": " ", "body": "b"},
        "blank body": {"title": "t", "body": " "},
        "long body": {"title": "t", "body": "b" * 20001},
        "season on movie": {"title": "t", "body": "b", "link": {"media_type": "movie", "tmdb_id": 10, "season": 1}},
        "unknown title": {"title": "t", "body": "b", "link": {"media_type": "tv", "tmdb_id": 99}},
    }.items():
        snapshot(f"topic {label}", answer(client.post("/api/forum/categories/general/topics", json=body)))
    snapshot("topic staff room", answer(client.post("/api/forum/categories/staff/topics", json={"title": "t", "body": "b"})))
    snapshot("topic news", answer(client.post("/api/forum/categories/news/topics", json={"title": "t", "body": "b"})))
    snapshot("topic", answer(client.post("/api/forum/categories/general/topics", json={
        "title": " Hello world ", "body": "First **post** with apples", "link": {"media_type": "tv", "tmdb_id": 20, "season": 2}})))
    snapshot("draft", answer(client.post("/api/forum/categories/general/topics", json={
        "title": "My draft", "body": "secret pears", "draft": True})))
    hello, draft = ids(db, "forum_topic", "title", "Hello world"), ids(db, "forum_topic", "title", "My draft")

    with as_user(client, "bob") as bob:
        snapshot("bob sees draft", answer(bob.get(f"/api/forum/topics/{draft}")))
        snapshot("bob topics", answer(bob.get("/api/forum/categories/general/topics")))
        for i in range(3):
            assert bob.post(f"/api/forum/topics/{hello}/posts", json={"body": f"reply {i} apples"}).status_code == 201
        snapshot("bob reply to draft", answer(bob.post(f"/api/forum/topics/{draft}/posts", json={"body": "x"})))
        snapshot("bob reply bad", answer(bob.post("/api/forum/topics/x/posts", json={"body": 5})))
        snapshot("bob reply blank", answer(bob.post(f"/api/forum/topics/{hello}/posts", json={"body": "  "})))
        snapshot("bob edits ann's topic", answer(bob.patch(f"/api/forum/topics/{hello}", json={"title": "x"})))
        snapshot("bob pins", answer(bob.patch(f"/api/forum/topics/{hello}", json={"pinned": True})))
        snapshot("bob deletes", answer(bob.delete(f"/api/forum/topics/{hello}")))
    assert eventually(lambda: db.execute("SELECT reply_count FROM forum_topic WHERE id = %s", (hello,)).fetchone()[0] == 3)
    posts = [r[0] for r in db.execute("SELECT id FROM forum_post WHERE topic_id = %s ORDER BY id", (hello,))]

    snapshot("ann topic", answer(client.get(f"/api/forum/topics/{hello}")))
    snapshot("ann topic unread", answer(client.get(f"/api/forum/topics/{hello}?unread=true")))
    snapshot("ann topic page 0", answer(client.get(f"/api/forum/topics/{hello}?page=0")))
    snapshot("ann topic post", answer(client.get(f"/api/forum/topics/{hello}?post={posts[2]}")))
    snapshot("ann topic other post", answer(client.get(f"/api/forum/topics/{hello}?post=999999")))
    snapshot("ann topic page 9", answer(client.get(f"/api/forum/topics/{hello}?page=9")))
    snapshot("ann topic bad query", answer(client.get("/api/forum/topics/x?page=0&post=y&unread=z")))
    snapshot("categories unread", answer(client.get("/api/forum/categories")))
    snapshot("read", answer(client.post(f"/api/forum/topics/{hello}/read", json={"post_id": posts[2]})))
    snapshot("read other", answer(client.post(f"/api/forum/topics/{hello}/read", json={"post_id": 999999})))
    snapshot("read missing", answer(client.post(f"/api/forum/topics/{hello}/read", json={})))
    snapshot("ann edits bob's post", answer(client.patch(f"/api/forum/posts/{posts[1]}", json={"body": "x"})))
    snapshot("ann edits own", answer(client.patch(f"/api/forum/posts/{posts[0]}", json={"body": " Edited first "})))
    snapshot("ann removes first", answer(client.post(f"/api/forum/posts/{posts[0]}/remove")))
    snapshot("ann removes bob's", answer(client.post(f"/api/forum/posts/{posts[1]}/remove")))
    snapshot("ann restores", answer(client.post(f"/api/forum/posts/{posts[1]}/restore")))
    snapshot("ann deletes with replies", answer(client.delete(f"/api/forum/topics/{hello}")))
    snapshot("ann renames", answer(client.patch(f"/api/forum/topics/{hello}", json={
        "title": "Hello again", "link": None, "pinned": None})))
    snapshot("ann publishes", answer(client.post(f"/api/forum/topics/{draft}/publish")))
    snapshot("ann publishes again", answer(client.post(f"/api/forum/topics/{draft}/publish")))

    with as_user(client, "mod") as mod:
        snapshot("mod removes", answer(mod.post(f"/api/forum/posts/{posts[1]}/remove")))
        snapshot("mod removes again", answer(mod.post(f"/api/forum/posts/{posts[1]}/remove")))
        snapshot("mod edits", answer(mod.patch(f"/api/forum/posts/{posts[2]}", json={"body": "moderated"})))
        snapshot("mod locks and moves", answer(mod.patch(f"/api/forum/topics/{hello}", json={
            "locked": True, "pinned": True, "category_id": ids(db, "forum_category", "name", "Quiet")})))
        snapshot("mod moves nowhere", answer(mod.patch(f"/api/forum/topics/{hello}", json={"category_id": 999999})))
        snapshot("mod topic", answer(mod.get(f"/api/forum/topics/{hello}")))
        snapshot("mod news", answer(mod.post("/api/forum/categories/news/topics", json={
            "title": "Big news", "body": "First paragraph with **bold**.\n\nSecond paragraph."})))
        snapshot("mod staff topic", answer(mod.post("/api/forum/categories/staff/topics", json={"title": "Staff only", "body": "apples"})))
    with as_user(client, "bob") as bob:
        snapshot("bob replies to locked", answer(bob.post(f"/api/forum/topics/{hello}/posts", json={"body": "x"})))
        snapshot("bob edits in locked", answer(bob.patch(f"/api/forum/posts/{posts[3]}", json={"body": "x"})))
        snapshot("bob sees removed", answer(bob.get(f"/api/forum/topics/{hello}")))
        snapshot("bob search", answer(bob.get("/api/forum/search?q=apples")))
        snapshot("bob search none", answer(bob.get("/api/forum/search?q=%20%20")))
        snapshot("bob search bad", answer(bob.get("/api/forum/search?page=0&q=" + "x" * 201)))
        snapshot("bob search title", answer(bob.get("/api/forum/search?q=hello")))
        snapshot("bob title topics", answer(bob.get("/api/forum/titles/tv/20")))
        snapshot("bob title bad", answer(bob.get("/api/forum/titles/book/x")))
        snapshot("bob news", answer(bob.get("/api/forum/news")))
        news = ids(db, "forum_topic", "title", "Big news")
        snapshot("bob dismisses", answer(bob.post(f"/api/forum/news/{news}/dismiss")))
        snapshot("bob news after", answer(bob.get("/api/forum/news")))
        snapshot("bob staff topic", answer(bob.get(f"/api/forum/topics/{ids(db, 'forum_topic', 'title', 'Staff only')}")))
        snapshot("bob read-all category", answer(bob.post("/api/forum/read-all", json={
            "category_id": ids(db, "forum_category", "name", "General")})))
        snapshot("bob read-all staff", answer(bob.post("/api/forum/read-all", json={
            "category_id": ids(db, "forum_category", "name", "Staff")})))
        snapshot("bob read-all", answer(bob.post("/api/forum/read-all", json={})))
        snapshot("bob categories", answer(bob.get("/api/forum/categories")))
        snapshot("bob preview", answer(bob.post("/api/forum/preview", json={"text": "*hi* <b>x</b>"})))
    with as_user(client, "mod") as mod:
        snapshot("mod search", answer(mod.get("/api/forum/search?q=apples")))
        snapshot("mod deletes", answer(mod.delete(f"/api/forum/topics/{hello}")))
    assert eventually(lambda: db.execute("SELECT count(*) FROM forum_topic WHERE id = %s", (hello,)).fetchone()[0] == 0)
    snapshot("events", [[r[0], re.sub(r"/\d+$", "/<id>", r[1]), r[2]] for r in db.execute(
        "SELECT payload->>'type', payload->'topic'->>'path', (payload->'category') - 'id' FROM outbox_event"
        " ORDER BY payload->'topic'->>'title'")])
    snapshot("activity", activity(db))
