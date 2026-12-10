"""Header links a manager hides from members (setting nav.hidden)."""

from tests.conftest import login, make_user


def test_manager_hides_nav_items_from_members(client, db):
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    assert client.get("/api/group").json()["nav_hidden"] == []

    r = client.patch("/api/group", json={"nav_hidden": ["stats", "history", "stats"]})
    assert r.status_code == 200, r.text
    # Stored once each, in header order.
    assert r.json()["nav_hidden"] == ["history", "stats"]
    assert client.get("/api/session").json()["nav_hidden"] == ["history", "stats"]
    entry = client.get("/api/activity").json()["items"][0]
    assert entry["action"] == "settings.group"

    # Members get the list too; the header hides the links for them.
    client.cookies.clear()
    login(client, "ann")
    assert client.get("/api/session").json()["nav_hidden"] == ["history", "stats"]
    # Hiding a link doesn't close the page.
    assert client.get("/api/claims/history").status_code == 200
    # Only managers change it.
    assert client.patch("/api/group", json={"nav_hidden": []}).status_code == 403


def test_unknown_nav_item_is_rejected(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    r = client.patch("/api/group", json={"nav_hidden": ["browse"]})
    assert r.status_code == 422


def test_anonymous_session_has_no_hidden_items(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    client.patch("/api/group", json={"nav_hidden": ["forum"]})
    client.cookies.clear()
    assert client.get("/api/session").json()["nav_hidden"] == []


def test_docs_link_can_be_hidden(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    r = client.patch("/api/group", json={"nav_hidden": ["docs", "tools"]})
    assert r.status_code == 200, r.text
    assert r.json()["nav_hidden"] == ["tools", "docs"]
