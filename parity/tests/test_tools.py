"""Tools module (from backend/tests/test_tools.py): settings, tools and
releases, Markdown, acknowledgments, ordering and the tool.released event."""

from contextlib import contextmanager

import pytest

from conftest import answer, eventually, login, make_user, set_setting


@pytest.fixture
def people(db):
    return {name: make_user(db, name, role) for name, role in
            [("ann", "member"), ("bob", "member"), ("boss", "manager"), ("root", "admin")]}


@contextmanager
def as_user(client, name):
    with client.browser(same_address=False) as b:
        login(b, name)
        yield b


def activity(db):
    return [list(r) for r in db.execute(
        "SELECT action, target_type, target_label, details FROM activity_entry WHERE action LIKE 'tool%%'"
        " OR action = 'settings.tools' ORDER BY id")]


def test_disabled_and_settings(client, db, people, snapshot):
    for method, path in [("get", "/api/tools"), ("post", "/api/tools"), ("put", "/api/tools/1/ack"),
                         ("post", "/api/tools/ack-all"), ("patch", "/api/tools/1"), ("delete", "/api/tools/1"),
                         ("put", "/api/tools/order"), ("post", "/api/tools/1/releases"),
                         ("patch", "/api/tools/releases/1"), ("delete", "/api/tools/releases/1"),
                         ("post", "/api/tools/preview")]:
        snapshot(f"anonymous {method} {path}", answer(client.request(method.upper(), path)))
    login(client, "root")
    snapshot("get", answer(client.get("/api/tools/settings")))
    snapshot("bad", answer(client.patch("/api/tools/settings", json={"enabled": "maybe", "acknowledgments": []})))
    snapshot("nothing", answer(client.patch("/api/tools/settings", json={"enabled": None})))
    snapshot("enable", answer(client.patch("/api/tools/settings", json={"enabled": "yes", "acknowledgments": False})))
    snapshot("acks off", answer(client.put("/api/tools/1/ack", json={})))
    snapshot("activity", activity(db))
    with as_user(client, "boss") as boss:
        snapshot("manager settings", answer(boss.get("/api/tools/settings")))


@pytest.fixture
def on(db, people):
    set_setting(db, "tools.enabled", True)
    return people


def test_tools_and_releases(client, db, on, snapshot):
    login(client, "boss")
    for label, body in {
        "missing": {},
        "types": {"name": 5, "description": None, "download_url": 3},
        "too long": {"name": "x" * 1101},
        "blank name": {"name": " \x1c "},
        "long name": {"name": "x" * 101},
        "long description": {"name": "ok", "description": "d" * 10001},
        "ftp link": {"name": "ok", "download_url": "ftp://x.y/z"},
        "no host": {"name": "ok", "download_url": "https:///path"},
        "spaces": {"name": "ok", "download_url": "https://x.y/a b"},
        "no scheme": {"name": "ok", "download_url": "x.y/z"},
        "long link": {"name": "ok", "download_url": "https://x.y/" + "a" * 500},
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/tools", json=body)))
    snapshot("create", answer(client.post("/api/tools", json={
        "name": "  Encoder  ", "description": "  Does **things**  ", "download_url": " HTTPS://example.com/dl "})))
    snapshot("create second", answer(client.post("/api/tools", json={"name": "Muxer", "download_url": ""})))
    snapshot("create taken", answer(client.post("/api/tools", json={"name": "encoder"})))
    snapshot("create quote", answer(client.post("/api/tools", json={"name": "it's"})))
    assert eventually(lambda: db.execute("SELECT count(*) FROM tool").fetchone()[0] == 3)
    enc, mux, quote = (db.execute("SELECT id FROM tool WHERE name = %s", (n,)).fetchone()[0]
                       for n in ("Encoder", "Muxer", "it's"))

    snapshot("patch missing", answer(client.patch("/api/tools/999999", json={})))
    snapshot("patch bad path", answer(client.patch("/api/tools/x", json={"name": 1})))
    snapshot("patch taken", answer(client.patch(f"/api/tools/{mux}", json={"name": "ENCODER"})))
    snapshot("patch nulls", answer(client.patch(f"/api/tools/{mux}", json={"name": None, "description": None})))
    snapshot("patch", answer(client.patch(f"/api/tools/{mux}", json={
        "name": "Muxer 2", "description": "new", "download_url": "http://m.x"})))
    snapshot("patch clear link", answer(client.patch(f"/api/tools/{mux}", json={"download_url": None})))
    snapshot("patch same", answer(client.patch(f"/api/tools/{enc}", json={"name": "Encoder"})))

    for label, body in {"missing": {}, "blank": {"version": " ", "changelog": "x"},
                        "no changelog": {"version": "1", "changelog": "  "},
                        "long version": {"version": "v" * 51, "changelog": "x"},
                        "types": {"version": 1, "changelog": "x", "important": "maybe", "announce": None}}.items():
        snapshot(f"release {label}", answer(client.post(f"/api/tools/{enc}/releases", json=body)))
    snapshot("release missing tool", answer(client.post("/api/tools/999999/releases", json={"version": "1", "changelog": "x"})))
    snapshot("release 1", answer(client.post(f"/api/tools/{enc}/releases", json={
        "version": " 1.0 ", "changelog": "- fixed\n- [link](https://x.y)\n\n| a | b |\n|---|---|\n| 1 | 2 |"})))
    snapshot("release taken", answer(client.post(f"/api/tools/{enc}/releases", json={"version": "1.0", "changelog": "x"})))
    snapshot("release 2", answer(client.post(f"/api/tools/{enc}/releases", json={
        "version": "2.0", "changelog": "big", "important": True, "announce": False})))
    assert eventually(lambda: db.execute("SELECT count(*) FROM tool_release").fetchone()[0] == 2)
    r1, r2 = (db.execute("SELECT id FROM tool_release WHERE version = %s", (v,)).fetchone()[0] for v in ("1.0", "2.0"))
    snapshot("edit taken", answer(client.patch(f"/api/tools/releases/{r1}", json={"version": "2.0"})))
    snapshot("edit missing", answer(client.patch("/api/tools/releases/999999", json={})))
    snapshot("edit", answer(client.patch(f"/api/tools/releases/{r1}", json={
        "version": "1.1", "changelog": "changed", "important": True})))
    snapshot("edit nothing", answer(client.patch(f"/api/tools/releases/{r1}", json={"version": None})))
    assert all(r[0] for r in db.execute(
        "SELECT payload->'tool'->>'path' = '/tools#tool-' || (payload->'tool'->>'id') FROM outbox_event"))
    snapshot("events", [list(r) for r in db.execute(
        "SELECT type, version, claim_id, payload - 'event_id' - 'occurred_at' #- '{tool,path}' FROM outbox_event"
        " ORDER BY (payload->'release'->>'id')::bigint")])

    snapshot("order bad", answer(client.put("/api/tools/order", json={"ids": [enc, enc, mux]})))
    snapshot("order missing one", answer(client.put("/api/tools/order", json={"ids": [enc]})))
    snapshot("order types", answer(client.put("/api/tools/order", json={"ids": ["x"]})))
    snapshot("order", answer(client.put("/api/tools/order", json={"ids": [quote, mux, enc]})))
    snapshot("preview", answer(client.post("/api/tools/preview", json={"text": "# Hi\n\n<script>x</script> **b**"})))
    snapshot("preview bad", answer(client.post("/api/tools/preview", json={"text": "x" * 21001})))

    def listing(c, query=""):
        status, body = answer(c.get("/api/tools" + query))
        return [status, body]

    snapshot("manager list", listing(client))
    snapshot("search", listing(client, "?q=CHANGED"))
    snapshot("search like", listing(client, "?q=%25"))
    snapshot("search long", listing(client, "?q=" + "x" * 201))
    with as_user(client, "ann") as ann:
        snapshot("member list", listing(ann))
        snapshot("member creates", answer(ann.post("/api/tools", json={"name": "x"})))
        snapshot("ack bad", answer(ann.put("/api/tools/x/ack", json={"release_id": "y", "acked": "z"})))
        snapshot("ack missing tool", answer(ann.put("/api/tools/999999/ack", json={"release_id": 1})))
        snapshot("ack no releases", answer(ann.put(f"/api/tools/{mux}/ack", json={})))
        snapshot("ack stale", answer(ann.put(f"/api/tools/{enc}/ack", json={"release_id": r1})))
        snapshot("ack", answer(ann.put(f"/api/tools/{enc}/ack", json={"release_id": r2})))
        snapshot("member list acked", listing(ann))
        snapshot("unack", answer(ann.put(f"/api/tools/{enc}/ack", json={"acked": False})))
        snapshot("ack all empty", answer(ann.post("/api/tools/ack-all", json={"releases": {}})))
        snapshot("ack all bad", answer(ann.post("/api/tools/ack-all", json={"releases": {"x": 1, "2": "y"}})))
        snapshot("ack all stale", answer(ann.post("/api/tools/ack-all", json={"releases": {str(enc): r1}})))
        snapshot("ack all unknown", answer(ann.post("/api/tools/ack-all", json={"releases": {str(mux): r1}})))
        snapshot("ack all", answer(ann.post("/api/tools/ack-all", json={"releases": {str(enc): r2}})))
    snapshot("manager list after acks", listing(client))

    snapshot("delete release missing", answer(client.delete("/api/tools/releases/999999")))
    snapshot("delete release", answer(client.delete(f"/api/tools/releases/{r2}")))
    snapshot("delete tool", answer(client.delete(f"/api/tools/{quote}")))
    snapshot("delete tool missing", answer(client.delete(f"/api/tools/{quote}")))
    assert eventually(lambda: db.execute("SELECT count(*) FROM tool").fetchone()[0] == 2)
    snapshot("activity", activity(db))


def test_limit(client, db, on, snapshot):
    db.execute("INSERT INTO tool (name, position) SELECT 'T' || n, n FROM generate_series(1, 200) n")
    login(client, "boss")
    snapshot("full", answer(client.post("/api/tools", json={"name": "one more"})))
