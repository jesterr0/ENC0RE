"""The built frontend, uploaded media and the version the core reports
(from backend/tests/test_security.py and test_version.py)."""

from __future__ import annotations

import subprocess

import pytest

from conftest import MEDIA_DIR, ROOT, Browser, command, login, make_user, serve


@pytest.fixture
def frontend(tmp_path):
    root = tmp_path / "build"
    (root / "_app" / "immutable").mkdir(parents=True)
    (root / "index.html").write_text("<p>app</p>")
    (root / "robots.txt").write_text("robots")
    (root / "_app" / "immutable" / "start.abc123.js").write_text("js")
    (tmp_path / "secret.txt").write_text("outside")
    (root / "linked.txt").symlink_to(tmp_path / "secret.txt")
    return root


def test_frontend_pages(frontend, db):
    with serve("frontend", ENC0RE_FRONTEND_DIR=str(frontend)) as url, Browser(url) as c:
        r = c.get("/")
        assert r.text == "<p>app</p>"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["cache-control"] == "no-cache"
        # The SPA routes unknown paths itself.
        assert c.get("/claims/mine").text == "<p>app</p>"
        assert c.get("/robots.txt").text == "robots"
        r = c.get("/_app/immutable/start.abc123.js")
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        # A link to a file outside the build is not followed.
        assert c.get("/linked.txt").text == "<p>app</p>"
        assert c.get("/../secret.txt").text == "<p>app</p>"
        r = c.get("/api/nope")
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_media_keeps_its_own_headers(client):
    name = "logo-0123456789abcdef.png"
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    (MEDIA_DIR / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    try:
        r = client.get(f"/media/{name}")
    finally:
        (MEDIA_DIR / name).unlink()
    assert r.status_code == 200, r.text
    assert r.headers["content-security-policy"].endswith("sandbox")
    assert r.headers["cache-control"].startswith("public, max-age=31536000")
    assert r.headers["x-frame-options"] == "DENY"
    # One header each, not the route's plus the middleware's.
    assert len(r.headers.get_list("content-security-policy")) == 1
    assert len(r.headers.get_list("x-content-type-options")) == 1


@pytest.mark.parametrize("modified", ["0", "1"])
def test_version_reports_the_source_build(db, modified):
    revision = "0123456789abcdef0123456789abcdef01234567"
    with serve("version", ENC0RE_BUILD_REVISION=revision, ENC0RE_BUILD_MODIFIED=modified) as url, \
            Browser(url) as c:
        assert "revision" not in c.get("/api/version").json()
        make_user(db, "alice")
        login(c, "alice")
        body = c.get("/api/version").json()
    assert body["revision"] == revision
    assert body["modified"] is (modified == "1")


def test_cli_version(client, db):
    make_user(db, "alice")
    login(client, "alice")
    version = client.get("/api/version").json()["version"]
    done = subprocess.run(command("--version"), cwd=ROOT / "parity", capture_output=True, text=True)
    assert done.returncode == 0
    assert done.stdout.strip() == f"enc0re {version}"
