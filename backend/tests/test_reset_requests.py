"""Password reset requests from the sign-in page: Admins see them and send the link."""

from fastapi.testclient import TestClient

from tests.conftest import login, make_user

ANON = {"X-CSRF-Token": "anonymous"}


def signed_out(client) -> TestClient:
    """Another browser on the same server (shares its rate limits)."""
    return TestClient(client.app)


def ask(client, username):
    return signed_out(client).post(
        "/api/auth/reset-request", json={"username": username}, headers=ANON
    )


def requested(client, username):
    members = client.get("/api/members").json()
    return next(m for m in members if m["username"] == username).get("reset_requested_at")


def test_same_answer_whether_or_not_the_account_exists(client, db):
    make_user(db, "sam")
    known, unknown = ask(client, "SAM"), ask(client, "nobody")
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content


def test_admins_see_the_request_and_issuing_a_link_answers_it(client, db):
    make_user(db, "sam")
    make_user(db, "root", role="admin")
    assert ask(client, "sam").status_code == 202
    login(client, "root")
    assert client.get("/api/session").json()["reset_requests"] == 1
    first = requested(client, "sam")
    assert first is not None
    # A repeat keeps the first time.
    assert ask(client, "sam").status_code == 202
    assert requested(client, "sam") == first

    sam = next(m for m in client.get("/api/members").json() if m["username"] == "sam")
    assert client.post(f"/api/members/{sam['id']}/password-reset", json={}).status_code == 201
    assert requested(client, "sam") is None
    assert client.get("/api/session").json()["reset_requests"] == 0


def test_managers_do_not_see_requests(client, db):
    make_user(db, "sam")
    make_user(db, "boss", role="manager")
    ask(client, "sam")
    login(client, "boss")
    assert client.get("/api/session").json()["reset_requests"] == 0
    assert requested(client, "sam") is None


def test_dismiss_is_admin_only_and_logged(client, db):
    sam = make_user(db, "sam")
    make_user(db, "boss", role="manager")
    make_user(db, "root", role="admin")
    ask(client, "sam")
    login(client, "boss")
    assert client.delete(f"/api/members/{sam.id}/reset-request").status_code == 403
    client.post("/api/auth/logout")
    del client.headers["X-CSRF-Token"]
    login(client, "root")
    assert client.delete(f"/api/members/{sam.id}/reset-request").status_code == 204
    assert requested(client, "sam") is None
    entries = client.get("/api/activity").json()
    items = entries["items"] if isinstance(entries, dict) else entries
    assert any(e["action"] == "member.reset_request_dismissed" for e in items)


def test_signing_in_clears_the_request(client, db):
    make_user(db, "sam")
    make_user(db, "root", role="admin")
    ask(client, "sam")
    login(signed_out(client), "sam")
    login(client, "root")
    assert requested(client, "sam") is None


def test_deactivated_accounts_are_ignored(client, db):
    sam = make_user(db, "sam")
    sam.is_active = False
    db.commit()
    make_user(db, "root", role="admin")
    assert ask(client, "sam").status_code == 202
    login(client, "root")
    assert requested(client, "sam") is None


def test_requests_are_limited_per_address(client, db):
    from enc0re.web.security import RESET_REQUESTS

    for _ in range(RESET_REQUESTS):
        assert ask(client, "anyone").status_code == 202
    r = ask(client, "anyone")
    assert r.status_code == 429
    assert "Retry-After" in r.headers
