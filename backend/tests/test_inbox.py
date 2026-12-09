"""Inbox privacy, suggestion removal, and competing staff decisions."""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from enc0re.inbox import send_notice
from enc0re.models import CatalogTitle, SuggestionRemovalRequest
from tests.conftest import login, make_user
from tests.test_api_tokens import MOVIE, catalog, switch  # noqa: F401

REMOVALS = "/api/suggestions/removals"
INBOX = "/api/inbox"


def request_removal(client, tmdb_id=100, reason="  A duplicate catalog entry.  "):
    return client.post(REMOVALS, json={"tmdb_id": tmdb_id, "reason": reason})


def browse(client, path="suggestions", media_type="movie", variant="res=1080p"):
    response = client.get(
        f"/api/{path}",
        params={"media_type": media_type, "variant": variant, "page_size": 100},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    return payload["total"], payload["items"][0]["tmdb_id"]


def test_approve_removes_only_from_suggestions_and_staff_can_restore(client, db, catalog):  # noqa: F811
    ann = make_user(db, "ann")
    staff = make_user(db, "manager", role="manager")
    db.add(CatalogTitle(media_type="movie", tmdb_id=101, title="Another Movie"))
    db.commit()
    login(client, "ann")
    assert browse(client) == (2, 100)
    assert request_removal(client, tmdb_id=99).status_code == 404
    assert request_removal(client, reason=" ").status_code == 422
    assert request_removal(client).status_code == 204
    assert request_removal(client).status_code == 409
    assert browse(client) == (2, 100)
    assert client.get(f"{INBOX}/counts").json() == {"unread": 0, "pending_removals": 0}
    assert client.get(REMOVALS).status_code == 403
    assert client.put(f"{REMOVALS}/1/decision", json={"decision": "approved"}).status_code == 403
    assert client.put(f"{REMOVALS}/1/restore").status_code == 403

    switch(client, "manager")
    assert client.get(f"{INBOX}/counts").json()["pending_removals"] == 1
    (pending,) = client.get(REMOVALS).json()["items"]
    assert pending["reason"] == "A duplicate catalog entry."
    assert pending["requested_by"] == "ann"
    request_id = pending["id"]
    assert (
        client.put(f"{REMOVALS}/{request_id}/decision", json={"decision": "approved"}).status_code
        == 204
    )
    assert client.get(REMOVALS).json()["total"] == 0
    assert client.get(REMOVALS, params={"view": "removed"}).json()["items"][0]["id"] == request_id
    assert browse(client) == (1, 101)

    switch(client, "ann")
    assert request_removal(client).status_code == 409
    assert browse(client) == (1, 101)
    assert browse(client, variant="res=2160p") == (1, 101)
    assert browse(client, media_type="tv")[1] == 100
    assert browse(client, path="browse") == (2, 100)
    allowed = client.get("/api/claims/check", params=MOVIE)
    assert allowed.status_code == 200 and allowed.json()["blocked"] is None
    assert client.get(f"{INBOX}/counts").json() == {"unread": 1, "pending_removals": 0}
    (notice,) = client.get(INBOX).json()["items"]
    assert notice["kind"] == "suggestions.removal_decision"
    assert notice["title"] == "Suggestion removal request approved"
    assert "The Movie" in notice["message"]
    assert notice["read_at"] is None

    switch(client, "manager")
    assert client.get(INBOX).json()["total"] == 0
    assert client.put(f"{INBOX}/{notice['id']}/read").status_code == 404
    assert client.put(f"{REMOVALS}/{request_id}/restore").status_code == 204
    assert client.put(f"{REMOVALS}/{request_id}/restore").status_code == 409
    assert client.get(REMOVALS, params={"view": "removed"}).json()["total"] == 0
    audit = db.get(SuggestionRemovalRequest, request_id)
    assert (audit.requested_by_id, audit.reviewed_by_id, audit.restored_by_id) == (
        ann.id,
        staff.id,
        staff.id,
    )
    assert audit.reviewed_at and audit.restored_at

    switch(client, "ann")
    assert browse(client) == (2, 100)
    assert request_removal(client).status_code == 204
    read_path = f"{INBOX}/{notice['id']}/read"
    assert client.put(read_path, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    read = client.put(read_path).json()["read_at"]
    assert read and client.put(read_path).json()["read_at"] == read
    assert client.get(f"{INBOX}/counts").json()["unread"] == 0


def test_competing_decisions_send_one_notice_and_dismissal_allows_new_request(client, db, catalog):  # noqa: F811
    make_user(db, "ann")
    make_user(db, "manager", role="manager")
    make_user(db, "admin", role="admin")
    login(client, "ann")
    with TestClient(client.app) as another_member:
        login(another_member, "ann")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(request_removal, (client, another_member)))
    assert sorted(result.status_code for result in results) == [204, 409]

    with TestClient(client.app) as manager, TestClient(client.app) as admin:
        login(manager, "manager")
        login(admin, "admin")
        (pending,) = manager.get(REMOVALS).json()["items"]
        decision_path = f"{REMOVALS}/{pending['id']}/decision"

        def dismiss(reviewer):
            return reviewer.put(decision_path, json={"decision": "dismissed"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(dismiss, (manager, admin)))
    assert sorted(result.status_code for result in results) == [204, 409]
    (notice,) = client.get(INBOX).json()["items"]
    assert notice["title"] == "Suggestion removal request dismissed"
    assert browse(client) == (1, 100)
    assert request_removal(client).status_code == 204


def test_inbox_can_display_other_notice_kinds_and_paginates(client, db):
    user = make_user(db, "ann")
    other = make_user(db, "bob")
    assert client.get(INBOX).status_code == 401
    assert client.get(f"{INBOX}/counts").status_code == 401
    for title in ("First notice", "Second notice"):
        send_notice(db, user.id, kind="example.notice", title=title, message="Message")
    send_notice(db, other.id, kind="example.notice", title="Private notice", message="Private")
    db.commit()
    login(client, "ann")
    first = client.get(INBOX, params={"page_size": 1}).json()
    second = client.get(INBOX, params={"page_size": 1, "page": 2}).json()
    assert first["total"] == second["total"] == 2
    assert first["items"][0]["title"] == "Second notice"
    assert second["items"][0]["title"] == "First notice"
