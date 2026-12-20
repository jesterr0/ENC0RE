"""Checklists: access rules, items, Markdown import and export, sharing and
ETags (from backend/tests/test_checklists.py)."""

import re
from contextlib import contextmanager

import pytest

from conftest import answer, eventually, login, make_user


@pytest.fixture
def people(db):
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("bob", "member"), ("boss", "manager"), ("root", "admin"), ("carl", "member")]}
    db.execute("UPDATE app_user SET is_active = false WHERE username = 'carl'")
    return ids


@contextmanager
def as_user(client, name):
    with client.browser(same_address=False) as b:
        login(b, name)
        yield b


def list_id(db, name):
    assert eventually(lambda: db.execute("SELECT id FROM checklist WHERE name = %s", (name,)).fetchone())
    return db.execute("SELECT id FROM checklist WHERE name = %s", (name,)).fetchone()[0]


def detail(client, lid):
    r = client.get(f"/api/lists/{lid}")
    if r.status_code != 200:
        return answer(r)
    body = r.json()
    return [200, {**body, "items": [[i["title"], i["note"], i["done"]] for i in body["items"]]}]


def test_lists_items_and_sharing(client, db, people, snapshot):
    login(client, "ann")
    snapshot("create", answer(client.post("/api/lists", json={
        "name": "  My\nList\r\nOne  ", "description": "  first line \n second  "})))
    lid = list_id(db, "My List One")
    snapshot("create group", answer(client.post("/api/lists", json={"name": "Group list", "visibility": "group"})))
    gid = list_id(db, "Group list")
    snapshot("add items", answer(client.post(f"/api/lists/{lid}/items", json={"text": (
        "# Heading\n- [x] Done - with note\n* plain bullet\n[ ] bare task\n---\n> quote\n"
        " - - only note\nword \\- dash - n\n\x1cseparator line\n")})))
    assert eventually(lambda: db.execute(
        "SELECT count(*) FROM checklist_item WHERE checklist_id = %s", (lid,)).fetchone()[0] == 6)
    snapshot("owner detail", detail(client, lid))
    item_ids = [r[0] for r in db.execute("SELECT id FROM checklist_item WHERE checklist_id = %s ORDER BY id", (lid,))]

    snapshot("share bob", answer(client.put(f"/api/lists/{lid}/members", json={"username": "  BOB  "})))
    snapshot("share boss editor", answer(client.put(f"/api/lists/{lid}/members", json={"username": "boss", "can_edit": True})))
    snapshot("share owner", answer(client.put(f"/api/lists/{lid}/members", json={"username": "ann"})))
    snapshot("share inactive", answer(client.put(f"/api/lists/{lid}/members", json={"username": "carl"})))
    snapshot("share unknown", answer(client.put(f"/api/lists/{lid}/members", json={"username": "nobody"})))
    snapshot("share bad", answer(client.put(f"/api/lists/{lid}/members", json={"username": " b ", "can_edit": "maybe"})))
    snapshot("detail with members", detail(client, lid))

    with as_user(client, "bob") as bob:
        snapshot("viewer detail", detail(bob, lid))
        snapshot("viewer add", answer(bob.post(f"/api/lists/{lid}/items", json={"text": "x"})))
        snapshot("viewer visibility", answer(bob.put(f"/api/lists/{lid}/visibility", json={"visibility": "group"})))
        snapshot("viewer index", [[c["name"], c["owner"], c["item_count"], c["done_count"]]
                                  for c in bob.get("/api/lists").json()])
        snapshot("group list editable", answer(bob.patch(f"/api/lists/{gid}", json={
            "name": "Group list", "description": "edited by bob"})))
        snapshot("group list manage", answer(bob.delete(f"/api/lists/{gid}")))

    snapshot("patch item", answer(client.patch(f"/api/lists/{lid}/items/{item_ids[1]}", json={
        "title": " New\ntitle ", "note": "a\nb", "done": True})))
    snapshot("patch nothing", answer(client.patch(f"/api/lists/{lid}/items/{item_ids[2]}", json={})))
    snapshot("patch nulls", answer(client.patch(f"/api/lists/{lid}/items/{item_ids[2]}", json={
        "title": None, "note": None, "done": None})))
    snapshot("patch bad", answer(client.patch(f"/api/lists/{lid}/items/{item_ids[2]}", json={
        "title": "  ", "note": "x" * 1001, "done": "maybe"})))
    snapshot("patch other list's item", answer(client.patch(f"/api/lists/{gid}/items/{item_ids[0]}", json={"done": True})))
    snapshot("delete item", answer(client.delete(f"/api/lists/{lid}/items/{item_ids[0]}")))
    snapshot("delete item again", answer(client.delete(f"/api/lists/{lid}/items/{item_ids[0]}")))
    assert eventually(lambda: db.execute(
        "SELECT count(*) FROM checklist_item WHERE checklist_id = %s", (lid,)).fetchone()[0] == 5)

    r = client.get(f"/api/lists/{lid}/export")
    snapshot("export", [r.status_code, r.headers["content-type"], r.headers["content-disposition"].replace(str(lid), "<id>"),
                        r.text])

    snapshot("unshare bob", answer(client.delete(f"/api/lists/{lid}/members/{people['bob']}")))
    snapshot("unshare nobody", answer(client.delete(f"/api/lists/{lid}/members/999999")))
    with as_user(client, "bob") as bob:
        snapshot("bob after unshare", detail(bob, lid))
    snapshot("visibility", answer(client.put(f"/api/lists/{lid}/visibility", json={"visibility": "group"})))
    snapshot("index", [[c["name"], c["owner"], c["visibility"], c["item_count"], c["done_count"]]
                       for c in client.get("/api/lists").json()])
    snapshot("delete list", answer(client.delete(f"/api/lists/{lid}")))
    assert eventually(lambda: db.execute("SELECT count(*) FROM checklist").fetchone()[0] == 1)
    snapshot("deleted detail", detail(client, lid))


def test_staff_access(client, db, people, snapshot):
    for owner, name in [("ann", "Member list"), ("root", "Admin list")]:
        with as_user(client, owner) as b:
            assert b.post("/api/lists", json={"name": name}).status_code == 201
    member_list, admin_list = list_id(db, "Member list"), list_id(db, "Admin list")
    db.execute("INSERT INTO checklist (owner_id, name) VALUES (NULL, 'Orphan')")
    orphan = list_id(db, "Orphan")
    with as_user(client, "boss") as boss:
        snapshot("manager index", [[c["name"], c["owner"]] for c in boss.get("/api/lists").json()])
        snapshot("manager member list", detail(boss, member_list))
        snapshot("manager admin list", detail(boss, admin_list))
        snapshot("manager orphan", detail(boss, orphan))
        snapshot("manager deletes member list", answer(boss.delete(f"/api/lists/{member_list}")))
    with as_user(client, "bob") as bob:
        snapshot("member index", bob.get("/api/lists").json())
        snapshot("member sees private", detail(bob, admin_list))


def test_etags(client, db, people, snapshot):
    login(client, "ann")
    r = client.get("/api/lists")
    uid = people["ann"]
    assert r.headers["etag"] == f'W/"lists.0.0.{uid}.member"'
    assert client.get("/api/lists", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    client.post("/api/lists", json={"name": "Tagged"})
    lid = list_id(db, "Tagged")

    def stamp():
        return db.execute("SELECT updated_at FROM checklist WHERE id = %s", (lid,)).fetchone()[0].timestamp()

    r = client.get("/api/lists")
    assert r.headers["etag"] == f'W/"lists.1.{stamp()}.{uid}.member"'
    r = client.get(f"/api/lists/{lid}")
    tag = r.headers["etag"]
    assert tag == f'W/"list.{lid}.{stamp()}.{uid}.member.11"'
    unchanged = client.get(f"/api/lists/{lid}", headers={"If-None-Match": tag})
    snapshot("unchanged", [unchanged.status_code, unchanged.text, unchanged.headers["etag"] == tag])
    assert client.get(f"/api/lists/{lid}", headers={"If-None-Match": tag + "x"}).status_code == 200
    client.post(f"/api/lists/{lid}/items", json={"text": "one"})
    assert eventually(lambda: client.get(f"/api/lists/{lid}", headers={"If-None-Match": tag}).status_code == 200)
    r = client.get(f"/api/lists/{lid}")
    assert r.headers["etag"] == f'W/"list.{lid}.{stamp()}.{uid}.member.11"'
    snapshot("tag shape", re.sub(r"\d+", "N", r.headers["etag"]))


def test_refusals(client, db, people, snapshot):
    assert client.get("/api/lists").status_code == 401
    login(client, "ann")
    client.post("/api/lists", json={"name": "Mine"})
    lid = list_id(db, "Mine")
    for label, body in {
        "empty name": {"name": "   "},
        "long name": {"name": "x" * 121},
        "nul name": {"name": "a\x00b"},
        "long description": {"name": "ok", "description": "x" * 2001},
        "nul description": {"name": "ok", "description": "\x00"},
        "bad visibility": {"name": "ok", "visibility": "public"},
        "types": {"name": 5, "description": None},
        "missing": {},
        "not object": ["x"],
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/lists", json=body)))
    snapshot("broken json", answer(client.post("/api/lists", content=b'{"name": ', headers={"Content-Type": "application/json"})))
    for label, path in {
        "zero": "/api/lists/0", "negative": "/api/lists/-1", "text": "/api/lists/abc",
        "huge": "/api/lists/9223372036854775808", "missing": "/api/lists/999999",
    }.items():
        snapshot(f"detail {label}", answer(client.get(path)))
    snapshot("patch path and body", answer(client.patch("/api/lists/0", json={"name": ""})))
    snapshot("patch missing description", answer(client.patch(f"/api/lists/{lid}", json={"name": "x"})))
    snapshot("item paths", answer(client.patch("/api/lists/0/items/abc", json={"done": "x"})))
    snapshot("delete item paths", answer(client.delete("/api/lists/x/items/0")))
    for label, body in {
        "empty text": {"text": ""},
        "only headings": {"text": "# a\n---\n> b"},
        "long title": {"text": "x" * 301},
        "long note": {"text": "t - " + "n" * 1001},
        "nul": {"text": "a\x00"},
        "missing": {},
    }.items():
        snapshot(f"items {label}", answer(client.post(f"/api/lists/{lid}/items", json=body)))
    db.execute(
        "INSERT INTO checklist_item (checklist_id, title) SELECT %s, 'x' FROM generate_series(1, 9999)", (lid,))
    snapshot("items over the limit", answer(client.post(f"/api/lists/{lid}/items", json={"text": "a\nb"})))
    snapshot("items to the limit", answer(client.post(f"/api/lists/{lid}/items", json={"text": "a"})))
    snapshot("visibility bad", answer(client.put(f"/api/lists/{lid}/visibility", json={"visibility": "x"})))
    snapshot("share missing", answer(client.put(f"/api/lists/{lid}/members", json={})))
    snapshot("unshare paths", answer(client.delete(f"/api/lists/{lid}/members/0")))
