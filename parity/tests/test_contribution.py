"""Contribution module (from backend/tests/test_contribution.py): settings,
standing, member views, adjustments, values set by hand and recomputes."""

import json

import pytest

from conftest import answer, eventually, login, make_user, set_setting


def plain(value):
    """`since` and `last_completion` are times the shared normalizer keeps."""
    if isinstance(value, dict):
        return {k: (v is not None if k in ("since", "last_completion") else plain(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def got(r):
    status, body = answer(r)
    return [status, plain(body)]


@pytest.fixture
def people(db):
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("Bob", "member"), ("cat", "member"), ("dee", "member"), ("boss", "manager"),
            ("root", "admin"), ("gone", "member")]}
    db.execute("UPDATE app_user SET is_active = false WHERE username = 'gone'")
    # Joined long ago, so below the minimum is "below", not "new"; cat is new.
    db.execute("UPDATE app_user SET created_at = now() - interval '200 days' WHERE username <> 'cat'")
    return ids


def activity(db, action):
    return [[row[0], row[1], row[2]] for row in db.execute(
        "SELECT target_type, target_label, details FROM activity_entry WHERE action = %s ORDER BY id", (action,))]


def test_disabled(client, db, people, snapshot):
    for method, path in [("get", "/api/contribution/me"), ("post", "/api/contribution/notice/dismiss"),
                         ("get", "/api/contribution/members"), ("get", "/api/contribution/members/1"),
                         ("post", "/api/contribution/members/1/recompute")]:
        snapshot(f"anonymous {method} {path}", answer(getattr(client, method)(path)))
    login(client, "ann")
    snapshot("member me", answer(client.get("/api/contribution/me")))
    snapshot("member members bad query", answer(client.get("/api/contribution/members?status=x")))
    snapshot("member settings", answer(client.get("/api/contribution/settings")))
    with client.browser(same_address=False) as boss:
        login(boss, "boss")
        snapshot("manager settings", answer(boss.get("/api/contribution/settings")))
    with client.browser(same_address=False) as root:
        login(root, "root")
        snapshot("admin settings", answer(root.get("/api/contribution/settings")))


def test_settings(client, db, people, snapshot):
    db.execute("INSERT INTO catalog_season (series_id, season_number, name, episode_count) VALUES (10, 1, 'S1', 7)")
    for member, media, tmdb, season, key in [("ann", "movie", 1, None, "res=2160p|src=bluray"),
                                             ("ann", "tv", 10, 1, "res=1080p"), ("Bob", "tv", 10, 2, "res=1080p"),
                                             ("Bob", "movie", 2, None, "res=1080p")]:
        db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, state,"
            " closed_at, completion_mode) VALUES (%s, %s, %s, %s, %s, 'T', 'completed', now() - interval '3 days',"
            " 'manual')", (people[member], media, tmdb, season, key))
    login(client, "root")
    snapshot("defaults", answer(client.get("/api/contribution/settings")))
    for label, body in {
        "types": {"enabled": "maybe", "window_days": 0, "minimum": -1, "grace_days": "x", "warning_days": 3651,
                  "backfill": None, "round_up_seasons": 2},
        "rules empty": {"rules": []},
        "rules not list": {"rules": {"a": 1}},
        "rule not object": {"rules": [5, "x"]},
        "rule fields": {"rules": [{"label": "", "match": {"A": 1}, "movie": -1, "episode": "x"}]},
        "rule match type": {"rules": [{"label": "x", "match": "res", "movie": 1}]},
        "rule match too many": {"rules": [{"label": "x", "match": {str(i): "a" for i in range(9)}, "movie": 1}]},
        "rule slug": {"rules": [{"label": "x", "match": {"Res": "2160p"}, "movie": 1}]},
        "rule values nothing": {"rules": [{"label": "Big", "movie": None}]},
        "rule values nothing quote": {"rules": [{"label": "it's"}]},
        "too many rules": {"rules": [{"label": "x", "movie": 1, "episode": 1}] * 33},
        "last not default": {"rules": [{"label": "x", "match": {"res": "2160p"}, "movie": 1, "episode": 1}]},
        "last values only movies": {"rules": [{"label": "x", "movie": 1}]},
        "not object": [],
    }.items():
        snapshot(f"patch {label}", answer(client.patch("/api/contribution/settings", json=body)))
    assert db.execute("SELECT count(*) FROM activity_entry").fetchone()[0] == 0

    snapshot("patch nothing", answer(client.patch("/api/contribution/settings", json={"enabled": None})))
    snapshot("patch enable", answer(client.patch("/api/contribution/settings", json={
        "enabled": True, "window_days": "30", "minimum": "1e1", "round_up_seasons": 1, "backfill": True,
        "rules": [{"label": "UHD", "match": {"res": "2160p\n"}, "movie": 3, "extra": 1},
                  {"label": "Default", "movie": 1, "episode": 0.35}]})))
    assert eventually(lambda: db.execute("SELECT count(*) FROM contribution_entry").fetchone()[0] == 4)
    snapshot("entries", [list(r) for r in db.execute(
        "SELECT u.username, e.kind, e.points::text, e.episodes, e.rule, e.earned_at = c.closed_at"
        " FROM contribution_entry e JOIN app_user u ON u.id = e.member_id JOIN claim c ON c.id = e.claim_id"
        " ORDER BY c.id")])
    snapshot("standings", [list(r) for r in db.execute(
        "SELECT u.username, s.status, s.notice_dismissed FROM contribution_standing s"
        " JOIN app_user u ON u.id = s.member_id ORDER BY u.username")])
    snapshot("same values again", answer(client.patch("/api/contribution/settings", json={
        "window_days": 30, "minimum": 10, "rules": [{"label": "UHD", "match": {"res": "2160p\n"}, "movie": 3.0},
                                                    {"label": "Default", "movie": 1, "episode": 0.35}]})))
    snapshot("clear minimum", answer(client.patch("/api/contribution/settings", json={"minimum": None})))
    snapshot("activity", activity(db, "settings.contribution"))
    snapshot("stored", [list(r) for r in db.execute(
        "SELECT key, value FROM instance_setting WHERE key LIKE 'contribution.%' ORDER BY key")])


@pytest.fixture
def enabled(db, people):
    set_setting(db, "contribution.enabled", True)
    set_setting(db, "contribution.window_days", 30)
    set_setting(db, "contribution.warning_days", 10)
    set_setting(db, "contribution.minimum", 5)
    set_setting(db, "contribution.rules", [
        {"label": "UHD", "match": {"res": "2160p"}, "episode": 1.25},
        {"label": "Default", "match": {}, "movie": 1, "episode": 0.5}])
    db.execute("INSERT INTO catalog_season (series_id, season_number, name, episode_count) VALUES (10, 1, 'S1', 8)")
    db.execute("INSERT INTO member_label (slug, name, color, position, min_points) VALUES ('low', 'Low', '#aabbcc', 1, 2)")
    db.execute("INSERT INTO member_label (slug, name, color, position, exempt) VALUES ('vip', 'VIP', '#aabbcc', 2, true)")
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label WHERE slug = 'low'",
               (people["dee"],))
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label WHERE slug = 'vip'",
               (people["boss"],))
    claims = {}
    for name, member, media, tmdb, season, key, state, days in [
        ("ann movie", "ann", "movie", 1, None, "res=1080p", "completed", 5),
        ("ann season", "ann", "tv", 10, 1, "res=2160p", "completed", 25),
        ("ann old", "ann", "movie", 3, None, "res=1080p", "completed", 90),
        ("bob season", "Bob", "tv", 11, 1, "res=1080p", "completed", 2),
        ("bob active movie", "Bob", "movie", 4, None, "res=1080p", "active", 1),
        ("bob active season", "Bob", "tv", 10, 1, "res=2160p", "active", 0),
    ]:
        claims[name] = db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, state,"
            " created_at, closed_at, completion_mode) VALUES (%s, %s, %s, %s, %s, %s, %s,"
            " now() - make_interval(days => %s + 1), CASE WHEN %s = 'completed' THEN now() - make_interval(days => %s) END,"
            " CASE WHEN %s = 'completed' THEN 'manual' END) RETURNING id",
            (people[member], media, tmdb, season, key, f"Title {tmdb}", state, days, state, days, state)).fetchone()[0]
    entries = {}
    for name, claim, points, episodes, rule, days in [
        ("ann movie", "ann movie", 1, None, "Default", 5),
        ("ann season", "ann season", 10, 8, "UHD", 25),
        ("ann old", "ann old", 1, None, "Default", 90),
        ("bob season", "bob season", None, None, "Default", 2),
    ]:
        entries[name] = db.execute(
            "INSERT INTO contribution_entry (member_id, kind, claim_id, points, episodes, rule, earned_at)"
            " SELECT member_id, 'claim', id, %s, %s, %s, now() - make_interval(days => %s) FROM claim WHERE id = %s"
            " RETURNING id", (points, episodes, rule, days, claims[claim])).fetchone()[0]
    entries["dee bonus"] = db.execute(
        "INSERT INTO contribution_entry (member_id, kind, points, earned_at, reason, category, actor_id)"
        " VALUES (%s, 'adjustment', 3.5, now() - interval '1 day', 'help', 'bonus', %s) RETURNING id",
        (people["dee"], people["boss"])).fetchone()[0]
    db.execute("INSERT INTO contribution_standing (member_id, status) VALUES (%s, 'at_risk'), (%s, 'below')",
               (people["ann"], people["Bob"]))
    return {"people": people, "claims": claims, "entries": entries}


def test_views(client, db, enabled, snapshot):
    people = enabled["people"]
    login(client, "ann")
    snapshot("me", got(client.get("/api/contribution/me")))
    snapshot("me all", got(client.get("/api/contribution/me?all=yes")))
    snapshot("me bad all", got(client.get("/api/contribution/me?all=maybe")))
    snapshot("members as member", got(client.get("/api/contribution/members")))
    snapshot("dismiss", got(client.post("/api/contribution/notice/dismiss")))
    assert eventually(lambda: db.execute(
        "SELECT notice_dismissed FROM contribution_standing WHERE member_id = %s", (people["ann"],)).fetchone()[0])
    snapshot("me dismissed", got(client.get("/api/contribution/me"))[1]["notice"])
    with client.browser(same_address=False) as bob:
        login(bob, "Bob")
        snapshot("bob me", got(bob.get("/api/contribution/me")))
    with client.browser(same_address=False) as boss:
        login(boss, "boss")
        snapshot("members", got(boss.get("/api/contribution/members")))
        snapshot("members below", got(boss.get("/api/contribution/members?status=below")))
        snapshot("members bad status", got(boss.get("/api/contribution/members?status=bad")))
        snapshot("member", got(boss.get(f"/api/contribution/members/{people['dee']}")))
        snapshot("member all", got(boss.get(f"/api/contribution/members/{people['ann']}?all=1")))
        snapshot("member inactive", got(boss.get(f"/api/contribution/members/{people['gone']}")))
        snapshot("member bad path", got(boss.get("/api/contribution/members/x?all=x")))


def test_changes(client, db, enabled, snapshot):
    people, entries = enabled["people"], enabled["entries"]
    login(client, "boss")
    ann = people["ann"]
    for label, body in {
        "types": {"points": "x", "reason": "", "category": "bad", "earned_on": "2026-13-01"},
        "bounds": {"points": 100001, "reason": "r" * 501, "earned_on": "2026-01-01T01:00"},
        "missing": {},
        "null": None,
    }.items():
        snapshot(f"adjust {label}", got(client.post(f"/api/contribution/members/{ann}/adjustments", json=body)))
    snapshot("adjust path and body", got(client.post("/api/contribution/members/x/adjustments", json={"points": "x"})))
    snapshot("adjust zero", got(client.post(f"/api/contribution/members/{ann}/adjustments",
                                            json={"points": 0, "reason": "r"})))
    snapshot("adjust inactive", got(client.post(f"/api/contribution/members/{people['gone']}/adjustments",
                                                json={"points": 1, "reason": "r"})))
    snapshot("adjust future", got(client.post(f"/api/contribution/members/{ann}/adjustments",
                                              json={"points": 1, "reason": "r", "earned_on": "2999-01-01"})))
    snapshot("adjust", got(client.post(f"/api/contribution/members/{ann}/adjustments",
                                       json={"points": -2.555, "reason": "  late  ", "category": "correction"})))
    snapshot("adjust backdated", got(client.post(f"/api/contribution/members/{ann}/adjustments",
                                                 json={"points": "4", "reason": "carry", "earned_on": "2020-02-03"})))

    for label, body in {"types": {"points": -1, "reason": 5}, "missing": {"points": 1}}.items():
        snapshot(f"points {label}", got(client.put(f"/api/contribution/entries/{entries['bob season']}/points", json=body)))
    snapshot("points adjustment entry", got(client.put(f"/api/contribution/entries/{entries['dee bonus']}/points",
                                                       json={"points": 1, "reason": "r"})))
    snapshot("points missing entry", got(client.put("/api/contribution/entries/999999/points",
                                                    json={"points": 1, "reason": "r"})))
    snapshot("points", got(client.put(f"/api/contribution/entries/{entries['bob season']}/points",
                                      json={"points": 4.125, "reason": " counted "})))
    snapshot("points again", got(client.put(f"/api/contribution/entries/{entries['bob season']}/points",
                                            json={"points": True, "reason": "again"})))

    # New rules: the 2160p season is now worth 0.25 an episode, movies 2.
    set_setting(db, "contribution.rules", [
        {"label": "UHD", "match": {"res": "2160p"}, "episode": 0.25},
        {"label": "Base", "match": {}, "movie": 2, "episode": 0.5}])
    snapshot("recompute", got(client.post(f"/api/contribution/members/{ann}/recompute")))
    snapshot("recompute again", got(client.post(f"/api/contribution/members/{ann}/recompute")))
    snapshot("recompute bob", got(client.post(f"/api/contribution/members/{people['Bob']}/recompute")))
    snapshot("recompute inactive", got(client.post(f"/api/contribution/members/{people['gone']}/recompute")))
    snapshot("recompute bad path", got(client.post("/api/contribution/members/1.5/recompute")))
    assert eventually(lambda: len(activity(db, "contribution.recomputed")) == 3)
    snapshot("entries", [list(r) for r in db.execute(
        "SELECT kind, points::text, episodes, rule, reason, category, actor_id IS NOT NULL, updated_at IS NOT NULL"
        " FROM contribution_entry ORDER BY id")])
    for action in ("contribution.adjusted", "contribution.value_set", "contribution.recomputed"):
        snapshot(action, activity(db, action))
    with client.browser(same_address=False) as ann_browser:
        login(ann_browser, "ann")
        snapshot("member adjusts", got(ann_browser.post(f"/api/contribution/members/{ann}/adjustments",
                                                        json={"points": 1, "reason": "r"})))
