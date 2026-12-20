"""The user guide served at ENC0RE_DOCS_PATH (ENC0RE_DOCS_DIR, ENC0RE_DOCS_ACCESS).

Each test starts its own server next to the session one, on the same
database, with the guide configured."""

from __future__ import annotations

import subprocess

import pytest

from conftest import ROOT, Browser, command, login, make_user, serve, server_env, set_setting


@pytest.fixture
def guide(tmp_path):
    root = tmp_path / "site"
    (root / "using" / "concepts").mkdir(parents=True)
    (root / "index.html").write_text("<p>home</p>")
    (root / "using" / "concepts" / "index.html").write_text("<p>concepts</p>")
    (tmp_path / "secret.txt").write_text("outside")
    return root


def guide_server(root, path="/docs", access="public"):
    return serve("docs", ENC0RE_DOCS_PATH=path, ENC0RE_DOCS_DIR=str(root), ENC0RE_DOCS_ACCESS=access)


def test_guide_is_served_at_its_path(guide, db):
    (guide / "using" / "external").mkdir()
    (guide / "using" / "external" / "index.html").symlink_to(guide.parent / "secret.txt")
    with guide_server(guide) as url, Browser(url) as c:
        assert c.get("/docs/using/external/").status_code == 404
        r = c.get("/docs")
        assert r.status_code == 308 and r.headers["location"] == "/docs/"
        assert c.get("/docs/").text == "<p>home</p>"
        r = c.get("/docs/using/concepts")
        assert r.status_code == 308 and r.headers["location"] == "/docs/using/concepts/"
        assert c.get("/docs/using/concepts/").text == "<p>concepts</p>"
        assert c.get("/docs/nope/").status_code == 404
        assert c.get("/docs/../secret.txt").status_code == 404
        assert c.get("/docs/%2e%2e/secret.txt").status_code == 404
        assert c.get("/api/branding").json()["docs_url"] == "/docs/"


def test_guide_is_off_without_a_path(guide, client):
    # The session server runs with ENC0RE_DOCS_PATH empty.
    assert client.get("/docs/").status_code == 404
    assert client.get("/api/branding").json()["docs_url"] is None


def test_guide_is_off_when_not_built(tmp_path, db):
    with guide_server(tmp_path / "missing") as url, Browser(url) as c:
        assert c.get("/docs/").status_code == 404
        assert c.get("/api/branding").json()["docs_url"] is None


def test_guide_path_keeps_its_folders_and_drops_a_trailing_slash(guide, db):
    with guide_server(guide, path="/help/guide/") as url, Browser(url) as c:
        assert c.get("/help/guide/").text == "<p>home</p>"
        assert c.get("/api/branding").json()["docs_url"] == "/help/guide/"


@pytest.mark.parametrize(
    "variable, value",
    [("ENC0RE_DOCS_PATH", v) for v in ("docs", "/api/docs", "/media", "/_app/x", "/a b")]
    + [("ENC0RE_DOCS_ACCESS", "staff")],
)
def test_bad_guide_settings_stop_the_server(variable, value, base_url):
    env = {**server_env(0), variable: value}
    done = subprocess.run(command("web", "--port", "0", "--no-migrate"), env=env,
                          cwd=ROOT / "parity", capture_output=True, text=True, timeout=30)
    assert done.returncode != 0
    assert variable in done.stdout + done.stderr


def test_members_only_guide_sends_strangers_to_sign_in(guide, db):
    (guide / "search").mkdir()
    (guide / "search" / "search_index.json").write_text("{}")
    with guide_server(guide, access="members") as url, Browser(url) as c:
        for page in ("/docs/", "/docs/using/concepts/", "/docs/search/search_index.json"):
            r = c.get(page)
            assert r.status_code == 303, page
            assert r.headers["location"].startswith("/login?next=%2Fdocs%2F")
        r = c.get("/docs/using/concepts/?q=claims")
        assert r.headers["location"] == "/login?next=%2Fdocs%2Fusing%2Fconcepts%2F%3Fq%3Dclaims"
        # A missing page doesn't reveal itself either.
        assert c.get("/docs/nope/").status_code == 303

        make_user(db, "ann")
        login(c, "ann")
        r = c.get("/docs/using/concepts/")
        assert r.text == "<p>concepts</p>"
        assert r.headers["cache-control"] == "private, no-cache"
        assert c.get("/docs/search/search_index.json").text == "{}"
        assert c.get("/docs/nope/").status_code == 404
        assert c.get("/docs/../secret.txt").status_code == 404


def test_members_only_guide_waits_for_required_two_factor(guide, db):
    make_user(db, "kim", role="admin")
    set_setting(db, "auth.require_two_factor", "managers")
    with guide_server(guide, access="members") as url, Browser(url) as c:
        login(c, "kim")
        r = c.get("/docs/")
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_public_guide_needs_no_session(guide, db):
    with guide_server(guide) as url, Browser(url) as c:
        r = c.get("/docs/")
        assert r.text == "<p>home</p>" and r.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("access, scope", [("public", "public"), ("members", "private")])
def test_hashed_theme_files_are_kept_by_the_browser(guide, db, access, scope):
    (guide / "assets").mkdir()
    (guide / "assets" / "main.66234c7e.min.css").write_text("a{}")
    (guide / "assets" / "favicon.png").write_text("x")
    with guide_server(guide, access=access) as url, Browser(url) as c:
        if access == "members":
            make_user(db, "ann")
            login(c, "ann")
        r = c.get("/docs/assets/main.66234c7e.min.css")
        assert r.headers["cache-control"] == f"{scope}, max-age=31536000, immutable"
        # A file without a hash in its name can change under the same name.
        assert c.get("/docs/assets/favicon.png").headers["cache-control"] != r.headers["cache-control"]
