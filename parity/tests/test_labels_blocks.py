"""Member labels and blocked titles (from backend/tests/test_labels.py and
test_blocks.py)."""

from contextlib import contextmanager

import pytest

from conftest import answer, login, make_user


def activity(db):
    return [list(r) for r in db.execute(
        "SELECT actor_name, action, target_type, target_label, details FROM activity_entry ORDER BY id")]


@pytest.fixture
def staff(db):
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("boss", "manager"), ("root", "admin"), ("mod", "manager")]}
    return ids


@contextmanager
def as_user(client, name):
    with client.browser(same_address=False) as b:
        login(b, name)
        yield b


# ---------------------------------------------------------------- labels



def labels(r):
    """The label list, with each member's label ids given as names: ids
    depend on the labels earlier tests made."""
    status, body = answer(r)
    if isinstance(body, dict) and isinstance(body.get("members"), dict):
        r_body = r.json()
        names = {l["id"]: l["name"] for l in r_body["labels"]}
        body["members"] = {m: [names.get(i, i) for i in ids] for m, ids in r_body["members"].items()}
    return [status, body]

def test_create_edit_and_list(client, db, staff, snapshot):
    login(client, "boss")
    for label, body in {
        "plain": {"name": "  Encoder   of the Month ", "color": "#AABBCC", "icon": "trophy", "colors_name": True},
        "same slug": {"name": "Encoder of the month!", "color": "#000000"},
        "café": {"name": "Café Crème", "color": "#123456", "icon": "", "visible": False},
        "clash": {"name": "encoder of the MONTH", "color": "#123456"},
        "policy by manager": {"name": "Mods", "color": "#123456", "forum_moderator": True},
        "bad color": {"name": "X", "color": "red"},
        "bad icon": {"name": "X", "color": "#123456", "icon": "nope"},
        "empty name": {"name": "   ", "color": "#123456"},
        "long name": {"name": "x" * 33, "color": "#123456"},
        "too long": {"name": "x" * 201, "color": "c" * 21},
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/labels", json=body)))
    with as_user(client, "root") as root:
        for label, body in {
            "policy": {"name": "Mods", "color": "#123456", "forum_moderator": True, "min_points": 0.125},
            "minimum": {"name": "Big", "color": "#123456", "min_points": 5},
            "bad minimum": {"name": "Neg", "color": "#123456", "min_points": -1},
            "huge minimum": {"name": "Huge", "color": "#123456", "min_points": 1e8},
        }.items():
            snapshot(f"admin create {label}", answer(root.post("/api/labels", json=body)))
    ids = {n: i for i, n in db.execute("SELECT id, name FROM member_label")}
    enc = ids["Encoder of the Month"]
    for label, body in {
        "rename": {"name": "Encoder of the Year", "color": "#ABCDEF"},
        "nulls": {"name": None, "icon": None, "visible": None},
        "same": {"colors_name": True},
        "clash": {"name": "café crème"},
        "make policy": {"exempt": True},
        "bad": {"color": "#12345"},
    }.items():
        snapshot(f"edit {label}", answer(client.patch(f"/api/labels/{enc}", json=body)))
    snapshot("edit policy label", answer(client.patch(f"/api/labels/{ids['Mods']}", json={"name": "Moderators"})))
    snapshot("edit missing", answer(client.patch("/api/labels/999999", json={})))
    with as_user(client, "root") as root:
        snapshot("admin edit policy", answer(root.patch(f"/api/labels/{ids['Mods']}",
                                                        json={"min_points": None, "exempt": True})))
        snapshot("admin edit minimum", answer(root.patch(f"/api/labels/{ids['Big']}", json={"min_points": 5.0})))
    snapshot("manager list", labels(client.get("/api/labels")))
    with as_user(client, "ann") as ann:
        snapshot("member list", labels(ann.get("/api/labels")))
    snapshot("activity", activity(db))


def test_limit_reorder_and_delete(client, db, staff, snapshot):
    login(client, "boss")
    for i in range(32):
        assert client.post("/api/labels", json={"name": f"L{i}", "color": "#000000"}).status_code == 201
    snapshot("limit", answer(client.post("/api/labels", json={"name": "One more", "color": "#000000"})))
    ids = [i for (i,) in db.execute("SELECT id FROM member_label ORDER BY position")]
    snapshot("missing ids", answer(client.put("/api/labels/order", json={"ids": ids[:-1]})))
    snapshot("duplicate", answer(client.put("/api/labels/order", json={"ids": [ids[0], *ids[:-1]]})))
    snapshot("too many", answer(client.put("/api/labels/order", json={"ids": ids + [1]})))
    snapshot("reordered", answer(client.put("/api/labels/order", json={"ids": list(reversed(ids))})))
    snapshot("positions", [list(r) for r in db.execute("SELECT name, position FROM member_label ORDER BY position")])
    snapshot("assign", answer(client.put(f"/api/members/{staff['ann']}/labels", json={"label_ids": ids[:2]})))
    snapshot("delete", answer(client.delete(f"/api/labels/{ids[0]}")))
    snapshot("delete again", answer(client.delete(f"/api/labels/{ids[0]}")))
    snapshot("left", [list(r) for r in db.execute("SELECT label_id IS NOT NULL FROM member_label_assignment")])
    snapshot("activity", activity(db)[-4:])


def test_assignment(client, db, staff, snapshot):
    login(client, "root")
    made = {}
    for name, extra in [("A", {}), ("B", {"visible": False}), ("Mod", {"forum_moderator": True})] + \
            [(f"N{i}", {}) for i in range(7)]:
        made[name] = client.post("/api/labels", json={"name": name, "color": "#111111", **extra}).json()["id"]
    path = f"/api/members/{staff['ann']}/labels"
    with as_user(client, "boss") as boss:
        snapshot("assign", answer(boss.put(path, json={"label_ids": [made["B"], made["A"]]})))
        snapshot("same again", answer(boss.put(path, json={"label_ids": [made["A"], made["B"], made["A"]]})))
        snapshot("policy by manager", answer(boss.put(path, json={"label_ids": [made["A"], made["Mod"]]})))
        snapshot("staff by manager", answer(boss.put(f"/api/members/{staff['mod']}/labels", json={"label_ids": []})))
        snapshot("too many", answer(boss.put(path, json={"label_ids": [made[f"N{i}"] for i in range(7)] + [made["A"], made["B"]]})))
        snapshot("unknown", answer(boss.put(path, json={"label_ids": [999999]})))
        snapshot("no member", answer(boss.put("/api/members/999999/labels", json={"label_ids": []})))
        snapshot("list too long", answer(boss.put(path, json={"label_ids": list(range(65))})))
    snapshot("admin policy", answer(client.put(path, json={"label_ids": [made["A"], made["Mod"]]})))
    snapshot("manager list", labels(client.get("/api/labels")))
    with as_user(client, "ann") as ann:
        snapshot("member list", labels(ann.get("/api/labels")))
        snapshot("member assigns", answer(ann.put(path, json={"label_ids": []})))
        snapshot("member creates", answer(ann.post("/api/labels", json={"name": "x", "color": "#000000"})))
    with client.browser(same_address=False) as anon:
        snapshot("anon", labels(anon.get("/api/labels")))
    snapshot("activity", activity(db)[-4:])


# ---------------------------------------------------------------- blocks


@pytest.fixture
def catalog(db):
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title) VALUES ('tv', 1399, 'Show'), ('movie', 603, 'Movie')")


def test_blocks(client, db, staff, catalog, snapshot):
    ann = staff["ann"]
    for season in (1, 2):
        db.execute("INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot)"
                   " VALUES (%s, 'tv', 1399, %s, 'res=2160p', 'Show')", (ann, season))
    login(client, "boss")
    for label, body in {
        "season": {"media_type": "tv", "tmdb_id": 1399, "season_number": 1, "reason": "  Licensing  "},
        "again same": {"media_type": "tv", "tmdb_id": 1399, "season_number": 1, "reason": "Licensing"},
        "again new reason": {"media_type": "tv", "tmdb_id": 1399, "season_number": 1, "reason": "Rights"},
        "whole": {"media_type": "tv", "tmdb_id": 1399, "reason": "Everything"},
        "movie": {"media_type": "movie", "tmdb_id": 603, "reason": "No"},
        "movie season": {"media_type": "movie", "tmdb_id": 603, "season_number": 1, "reason": "x"},
        "blank": {"media_type": "movie", "tmdb_id": 603, "reason": "   "},
        "long": {"media_type": "movie", "tmdb_id": 603, "reason": "x" * 501},
        "not in catalog": {"media_type": "movie", "tmdb_id": 9, "reason": "x"},
        "invalid": {"media_type": "book", "tmdb_id": 0, "season_number": 10000, "reason": "x" * 2001},
    }.items():
        snapshot(f"put {label}", answer(client.put("/api/blocks", json=body)))
    snapshot("list", answer(client.get("/api/blocks")))
    snapshot("page", answer(client.get("/api/blocks", params={"page": 2, "page_size": 2})))
    snapshot("bad page", answer(client.get("/api/blocks", params={"page": 0, "page_size": 101})))
    block = db.execute("SELECT id FROM title_block WHERE media_type = 'movie'").fetchone()[0]
    snapshot("delete", answer(client.delete(f"/api/blocks/{block}")))
    snapshot("delete again", answer(client.delete(f"/api/blocks/{block}")))
    with as_user(client, "ann") as member:
        snapshot("member list", answer(member.get("/api/blocks")))
        snapshot("member put", answer(member.put("/api/blocks", json={"media_type": "movie", "tmdb_id": 603, "reason": "x"})))
        snapshot("claim blocked", answer(member.post("/api/claims", json={
            "media_type": "tv", "tmdb_id": 1399, "season_number": 3, "variant_key": "res=2160p"})))
        snapshot("title history", answer(member.get("/api/titles/tv/1399/history")))
    snapshot("activity", activity(db))
