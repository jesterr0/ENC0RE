"""Tools module (docs/scope/tools.md)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re import events
from enc0re.markdown import render
from enc0re.models import OutboxEvent, ToolAck, User
from enc0re.worker.main import run_once
from tests.conftest import login, make_user
from tests.test_api_tokens import bearer, new_token
from tests.test_claim_events import _same_shape

ROOT = Path(__file__).resolve().parents[2]


def switch(client: TestClient, username: str) -> None:
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    login(client, username)


@pytest.fixture
def boss(client, db):
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    r = client.patch("/api/tools/settings", json={"enabled": True})
    assert r.status_code == 200 and r.json() == {"enabled": True, "acknowledgments": True}
    return client


def add_tool(client, name="Encode helper", **over) -> int:
    r = client.post("/api/tools", json={"name": name, **over})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def release(client, tool_id, version="1.0", **over) -> int:
    body = {"version": version, "changelog": "- First.", **over}
    r = client.post(f"/api/tools/{tool_id}/releases", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def tools(client, **params) -> dict:
    r = client.get("/api/tools", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def ack(client, tool_id, release_id, acked=True):
    return client.put(f"/api/tools/{tool_id}/ack", json={"release_id": release_id, "acked": acked})


def outbox(db) -> list[OutboxEvent]:
    db.expire_all()
    return list(db.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at)))


# ---------------------------------------------------------------- module switch


def test_off_by_default_and_blocked(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    assert client.get("/api/session").json()["tools_enabled"] is False
    for method, path in (
        ("get", "/api/tools"),
        ("post", "/api/tools"),
        ("put", "/api/tools/1/ack"),
        ("post", "/api/tools/ack-all"),
        ("post", "/api/tools/1/releases"),
        ("patch", "/api/tools/releases/1"),
        ("post", "/api/tools/preview"),
    ):
        r = getattr(client, method)(path, **({} if method == "get" else {"json": {}}))
        assert r.status_code == 404, (method, path, r.text)
        assert r.json()["detail"]["code"] == "module_disabled"
    # Settings stay reachable so a manager can switch it on.
    assert client.get("/api/tools/settings").json() == {"enabled": False, "acknowledgments": True}


def test_switching_off_keeps_the_data(boss):
    tool_id = add_tool(boss)
    boss.patch("/api/tools/settings", json={"enabled": False})
    assert boss.get("/api/tools").status_code == 404
    boss.patch("/api/tools/settings", json={"enabled": True})
    assert [t["id"] for t in tools(boss)["tools"]] == [tool_id]


# ---------------------------------------------------------------- permissions


def test_members_read_and_ack_but_never_edit(boss, db):
    tool_id = add_tool(boss)
    release_id = release(boss, tool_id)
    switch(boss, "ann")
    assert tools(boss)["tools"][0]["name"] == "Encode helper"
    assert ack(boss, tool_id, release_id).status_code == 200
    for method, path, body in (
        ("post", "/api/tools", {"name": "x"}),
        ("patch", f"/api/tools/{tool_id}", {"name": "x"}),
        ("delete", f"/api/tools/{tool_id}", None),
        ("put", "/api/tools/order", {"ids": [tool_id]}),
        ("post", f"/api/tools/{tool_id}/releases", {"version": "2", "changelog": "x"}),
        ("patch", f"/api/tools/releases/{release_id}", {"important": True}),
        ("delete", f"/api/tools/releases/{release_id}", None),
        ("post", "/api/tools/preview", {"text": "x"}),
        ("get", "/api/tools/settings", None),
        ("patch", "/api/tools/settings", {"enabled": False}),
    ):
        kwargs = {} if body is None else {"json": body}
        r = boss.request(method.upper(), path, **kwargs)
        assert r.status_code == 403, (method, path, r.text)


def test_anonymous_gets_401(boss):
    boss.cookies.clear()
    boss.headers["X-CSRF-Token"] = "anonymous"
    assert boss.get("/api/tools").status_code == 401
    assert boss.put("/api/tools/1/ack", json={"release_id": 1}).status_code == 401


# ---------------------------------------------------------------- tools and releases


def test_validation(boss):
    tool_id = add_tool(boss, "Encode helper", download_url="https://example.org/x")
    cases = [
        ("post", "/api/tools", {"name": "  "}, "invalid"),
        ("post", "/api/tools", {"name": "x" * 101}, "invalid"),
        ("post", "/api/tools", {"name": "ENCODE HELPER"}, "name_taken"),
        ("post", "/api/tools", {"name": "B", "download_url": "ftp://x"}, "invalid"),
        ("post", "/api/tools", {"name": "B", "download_url": "javascript:alert(1)"}, "invalid"),
        ("post", "/api/tools", {"name": "B", "description": "x" * 10_001}, "invalid"),
        ("post", f"/api/tools/{tool_id}/releases", {"version": "", "changelog": "x"}, "invalid"),
        ("post", f"/api/tools/{tool_id}/releases", {"version": "1", "changelog": " "}, "invalid"),
    ]
    for method, path, body, code in cases:
        r = boss.request(method.upper(), path, json=body)
        assert r.status_code in (409, 422), (body, r.text)
        assert r.json()["detail"]["code"] == code, body
    release(boss, tool_id, "1.0")
    r = boss.post(f"/api/tools/{tool_id}/releases", json={"version": "1.0", "changelog": "x"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "version_taken"
    # Another tool may use the same version.
    release(boss, add_tool(boss, "Other"), "1.0")
    assert (
        boss.post("/api/tools/999/releases", json={"version": "1", "changelog": "x"}).status_code
        == 404
    )


def test_edit_reorder_delete(boss, db):
    a, b, c = (add_tool(boss, n) for n in ("A", "B", "C"))
    assert [t["name"] for t in tools(boss)["tools"]] == ["A", "B", "C"]
    assert boss.put("/api/tools/order", json={"ids": [c, a, b]}).status_code == 204
    assert [t["name"] for t in tools(boss)["tools"]] == ["C", "A", "B"]
    r = boss.put("/api/tools/order", json={"ids": [c, a]})
    assert r.status_code == 422

    r = boss.patch(f"/api/tools/{a}", json={"name": "A2", "download_url": "https://e.org/a"})
    assert r.status_code == 200 and r.json()["download_url"] == "https://e.org/a"
    r = boss.patch(f"/api/tools/{a}", json={"download_url": None})
    assert r.json()["download_url"] is None and r.json()["name"] == "A2"

    rel = release(boss, b)
    r = boss.patch(f"/api/tools/releases/{rel}", json={"changelog": "- Fixed.", "important": True})
    assert r.status_code == 200 and r.json()["edited_at"] is not None
    shown = tools(boss)["tools"][2]["releases"][0]
    assert shown["important"] and shown["edited_by"] == "boss" and shown["author"] == "boss"
    assert shown["changelog_html"] == "<ul>\n<li>Fixed.</li>\n</ul>\n"

    assert boss.delete(f"/api/tools/{b}").status_code == 204
    assert [t["name"] for t in tools(boss)["tools"]] == ["C", "A2"]
    assert boss.delete(f"/api/tools/{b}").status_code == 404


def test_search(boss):
    a = add_tool(boss, "Encode helper", description="Runs **x264**")
    b = add_tool(boss, "Subtitle fixer")
    release(boss, b, "3.1-beta", changelog="Handles 100% of ASS files")
    names = lambda q: [t["name"] for t in tools(boss, q=q)["tools"]]  # noqa: E731
    assert names("encode") == ["Encode helper"]
    assert names("X264") == ["Encode helper"]
    assert names("beta") == ["Subtitle fixer"]
    assert names("100%") == ["Subtitle fixer"]
    assert names("_") == []
    assert names("") == ["Encode helper", "Subtitle fixer"]
    assert a


# ---------------------------------------------------------------- acknowledgments


def test_ack_follows_the_newest_release(boss, db):
    tool_id = add_tool(boss)
    first = release(boss, tool_id, "1.0")
    switch(boss, "ann")
    assert tools(boss)["outdated"] == 1
    r = ack(boss, tool_id, first)
    assert r.status_code == 200 and r.json() == {"outdated": 0, "important_outdated": 0}
    assert tools(boss)["tools"][0]["up_to_date"] is True
    assert boss.get("/api/session").json()["tools_outdated"] == 0

    switch(boss, "boss")
    second = release(boss, tool_id, "2.0", important=True)
    switch(boss, "ann")
    data = tools(boss)
    assert data["tools"][0]["up_to_date"] is False
    assert (data["outdated"], data["important_outdated"]) == (1, 1)
    session = boss.get("/api/session").json()
    assert (session["tools_outdated"], session["tools_important_outdated"]) == (1, 1)

    # Confirming the release the page showed before the new one came out is refused.
    r = ack(boss, tool_id, first)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "tool_updated"
    assert ack(boss, tool_id, second).json() == {"outdated": 0, "important_outdated": 0}
    # Unticking.
    assert ack(boss, tool_id, None, acked=False).json()["outdated"] == 1


def test_ack_all_is_all_or_nothing(boss, db):
    a, b = add_tool(boss, "A"), add_tool(boss, "B")
    ra, rb = release(boss, a), release(boss, b)
    switch(boss, "ann")
    shown = {str(a): ra, str(b): rb}
    switch(boss, "boss")
    rb2 = release(boss, b, "2.0")
    switch(boss, "ann")
    r = boss.post("/api/tools/ack-all", json={"releases": shown})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "tool_updated"
    assert db.scalar(select(ToolAck.id)) is None
    r = boss.post("/api/tools/ack-all", json={"releases": {str(a): ra, str(b): rb2}})
    assert r.json() == {"outdated": 0, "important_outdated": 0}


def test_tool_without_releases_cannot_be_acked(boss):
    tool_id = add_tool(boss)
    assert tools(boss)["tools"][0]["up_to_date"] is True
    r = ack(boss, tool_id, None)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_releases"


def test_deleting_the_newest_release_falls_back(boss, db):
    tool_id = add_tool(boss)
    first = release(boss, tool_id, "1.0")
    second = release(boss, tool_id, "2.0")
    switch(boss, "ann")
    ack(boss, tool_id, second)
    switch(boss, "boss")
    assert boss.delete(f"/api/tools/releases/{second}").status_code == 204
    switch(boss, "ann")
    data = tools(boss)
    assert [r["id"] for r in data["tools"][0]["releases"]] == [first]
    assert data["tools"][0]["up_to_date"] is False  # the ack went with the release
    assert db.scalar(select(ToolAck.id)) is None


def test_manager_counts_active_members(boss, db):
    tool_id = add_tool(boss)
    rel = release(boss, tool_id)
    make_user(db, "gone")
    for name in ("ann", "gone"):
        switch(boss, name)
        ack(boss, tool_id, rel)
    gone = db.scalar(select(User).where(User.username == "gone"))
    gone.is_active = False
    db.commit()
    switch(boss, "boss")
    data = tools(boss)
    assert data["member_count"] == 2  # boss and ann
    assert data["tools"][0]["up_to_date_count"] == 1
    switch(boss, "ann")
    assert tools(boss)["member_count"] == 0  # managers only


def test_acknowledgments_off(boss):
    tool_id = add_tool(boss)
    rel = release(boss, tool_id, important=True)
    boss.patch("/api/tools/settings", json={"acknowledgments": False})
    switch(boss, "ann")
    data = tools(boss)
    assert data["acknowledgments"] is False and data["outdated"] == 0
    assert data["tools"][0]["up_to_date"] is True
    session = boss.get("/api/session").json()
    assert session["tools_acknowledgments"] is False and session["tools_important_outdated"] == 0
    r = ack(boss, tool_id, rel)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "acknowledgments_disabled"


# ---------------------------------------------------------------- Markdown


def test_markdown_is_cleaned():
    html = render(
        "[x](javascript:alert(1)) [y](https://e.org) <script>bad()</script>"
        ' <a href="https://e.org" onclick="x">raw</a> ![shot](https://e.org/a.png)'
    )
    # Raw HTML and a javascript: link stay text; no tag carries a handler or script URL.
    tags = re.findall(r"<[^>]+>", html)
    assert not [t for t in tags if "javascript" in t or "onclick" in t or "script" in t]
    assert "&lt;script&gt;" in html
    assert '<a href="https://e.org" rel="noopener noreferrer nofollow">y</a>' in html
    assert "<img" not in html
    assert '<a href="https://e.org/a.png" rel="noopener noreferrer nofollow">shot</a>' in html
    assert render("   ") == ""


def test_preview(boss):
    r = boss.post("/api/tools/preview", json={"text": "**bold**"})
    assert r.json() == {"html": "<p><strong>bold</strong></p>\n"}


# ---------------------------------------------------------------- events


def test_release_publishes_tool_released(boss, db):
    tool_id = add_tool(boss, download_url="https://example.org/x")
    rel = release(boss, tool_id, "2.4.0", important=True, announce=False)
    (event,) = outbox(db)
    p = event.payload
    assert event.type == "tool.released" and event.claim_id is None
    assert set(p) == {"event_id", "type", "version", "occurred_at", "tool", "release"}
    assert p["tool"] == {
        "id": tool_id,
        "name": "Encode helper",
        "download_url": "https://example.org/x",
        "path": f"/tools#tool-{tool_id}",
    }
    assert p["release"]["id"] == rel and p["release"]["announce"] is False
    assert p["release"]["important"] is True and p["release"]["author"] == "boss"

    # Edits and deletions publish nothing.
    boss.patch(f"/api/tools/releases/{rel}", json={"changelog": "x"})
    boss.delete(f"/api/tools/releases/{rel}")
    assert len(outbox(db)) == 1

    doc = (ROOT / "docs/reference/contracts/completion-event.md").read_text("utf-8")
    examples = {
        (ex := json.loads(block))["type"]: ex
        for block in re.findall(r"```json\n(.*?)```", doc, re.S)
    }
    sys.path.insert(0, str(ROOT / "adapters" / "testkit" / "src"))
    from enc0re_testkit import sample_event

    assert _same_shape(p, examples["tool.released"])
    assert _same_shape(p, sample_event(event_type="tool.released"))


def test_only_subscribers_get_tool_released(boss, db):
    claims_only: list[dict] = []
    announcer: list[dict] = []
    events.register_consumer("claims-only", claims_only.append)
    events.register_consumer("announcer", announcer.append, events=["tool.released"])
    try:
        run_once()
        release(boss, add_tool(boss))
        run_once()
        assert claims_only == []
        assert [e["type"] for e in announcer] == ["tool.released"]
    finally:
        events.unregister_consumer("claims-only")
        events.unregister_consumer("announcer")


# ---------------------------------------------------------------- read API


def test_read_api_tools(boss, client):
    tool_id = add_tool(boss, download_url="https://example.org/x")
    add_tool(boss, "Empty")
    rel = release(boss, tool_id, "2.0", important=True)
    switch(boss, "ann")
    token = new_token(boss)["token"]
    with TestClient(client.app) as tool:
        r = tool.get("/api/v1/tools", headers=bearer(token))
        assert r.status_code == 200, r.text
        first, empty = r.json()
        assert set(first) == {"id", "name", "download_url", "latest", "up_to_date"}
        assert set(first["latest"]) == {"version", "important", "created_at"}
        assert first["latest"]["version"] == "2.0" and first["up_to_date"] is False
        assert empty["latest"] is None and empty["up_to_date"] is True

        ack(boss, tool_id, rel)
        assert tool.get("/api/v1/tools", headers=bearer(token)).json()[0]["up_to_date"] is True

        switch(boss, "boss")
        boss.patch("/api/tools/settings", json={"acknowledgments": False})
        assert tool.get("/api/v1/tools", headers=bearer(token)).json()[0]["up_to_date"] is None
        boss.patch("/api/tools/settings", json={"enabled": False})
        r = tool.get("/api/v1/tools", headers=bearer(token))
        assert r.status_code == 404 and r.json()["detail"]["code"] == "module_disabled"
