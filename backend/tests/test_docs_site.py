"""The user guide served at ENC0RE_DOCS_PATH (enc0re.web.docs_site)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from enc0re.config import Config, get_config
from enc0re.settings import set_setting
from tests.conftest import login, make_user


@pytest.fixture
def guide(tmp_path, monkeypatch):
    root = tmp_path / "site"
    (root / "using" / "concepts").mkdir(parents=True)
    (root / "index.html").write_text("<p>home</p>")
    (root / "using" / "concepts" / "index.html").write_text("<p>concepts</p>")
    (tmp_path / "secret.txt").write_text("outside")
    monkeypatch.setattr(get_config(), "docs_dir", str(root))
    return root


def app_client(monkeypatch, path: str) -> TestClient:
    from enc0re.web.app import create_app

    monkeypatch.setattr(get_config(), "docs_path", path)
    return TestClient(create_app())


def test_guide_is_served_at_its_path(monkeypatch, guide):
    (guide / "using" / "external").mkdir()
    (guide / "using" / "external" / "index.html").symlink_to(guide.parent / "secret.txt")
    with app_client(monkeypatch, "/docs") as c:
        assert c.get("/docs/using/external/").status_code == 404
        r = c.get("/docs", follow_redirects=False)
        assert r.status_code == 308 and r.headers["location"] == "/docs/"
        assert c.get("/docs/").text == "<p>home</p>"
        r = c.get("/docs/using/concepts", follow_redirects=False)
        assert r.status_code == 308 and r.headers["location"] == "/docs/using/concepts/"
        assert c.get("/docs/using/concepts/").text == "<p>concepts</p>"
        assert c.get("/docs/nope/").status_code == 404
        assert c.get("/docs/../secret.txt").status_code == 404
        assert c.get("/docs/%2e%2e/secret.txt").status_code == 404
        assert c.get("/api/branding").json()["docs_url"] == "/docs/"


def test_guide_is_off_without_a_path(monkeypatch, guide):
    with app_client(monkeypatch, "") as c:
        assert c.get("/docs/").status_code == 404
        assert c.get("/api/branding").json()["docs_url"] is None


def test_guide_is_off_when_not_built(monkeypatch, tmp_path):
    monkeypatch.setattr(get_config(), "docs_dir", str(tmp_path / "missing"))
    with app_client(monkeypatch, "/docs") as c:
        assert c.get("/docs/").status_code == 404
        assert c.get("/api/branding").json()["docs_url"] is None


@pytest.mark.parametrize("value", ["docs", "/api/docs", "/media", "/_app/x", "/a b", "/"])
def test_docs_path_must_be_a_free_site_path(value):
    if value == "/":
        assert Config(docs_path=value).docs_path == ""
        return
    with pytest.raises(ValidationError):
        Config(docs_path=value)


def test_docs_path_drops_a_trailing_slash():
    assert Config(docs_path="/help/guide/").docs_path == "/help/guide"


def test_members_only_guide_sends_strangers_to_sign_in(monkeypatch, guide, db):
    (guide / "search").mkdir()
    (guide / "search" / "search_index.json").write_text("{}")
    monkeypatch.setattr(get_config(), "docs_access", "members")
    with app_client(monkeypatch, "/docs") as c:
        for page in ("/docs/", "/docs/using/concepts/", "/docs/search/search_index.json"):
            r = c.get(page, follow_redirects=False)
            assert r.status_code == 303, page
            assert r.headers["location"].startswith("/login?next=%2Fdocs%2F")
        r = c.get("/docs/using/concepts/?q=claims", follow_redirects=False)
        assert r.headers["location"] == "/login?next=%2Fdocs%2Fusing%2Fconcepts%2F%3Fq%3Dclaims"
        # A missing page doesn't reveal itself either.
        assert c.get("/docs/nope/", follow_redirects=False).status_code == 303

        make_user(db, "ann")
        login(c, "ann")
        r = c.get("/docs/using/concepts/")
        assert r.text == "<p>concepts</p>"
        assert r.headers["cache-control"] == "private, no-cache"
        assert c.get("/docs/search/search_index.json").text == "{}"
        assert c.get("/docs/nope/").status_code == 404
        assert c.get("/docs/../secret.txt").status_code == 404


def test_members_only_guide_waits_for_required_two_factor(monkeypatch, guide, db):
    monkeypatch.setattr(get_config(), "docs_access", "members")
    make_user(db, "kim", role="admin")
    set_setting(db, "auth.require_two_factor", "managers")
    db.commit()
    with app_client(monkeypatch, "/docs") as c:
        login(c, "kim")
        r = c.get("/docs/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_public_guide_needs_no_session(monkeypatch, guide):
    with app_client(monkeypatch, "/docs") as c:
        r = c.get("/docs/")
        assert r.text == "<p>home</p>" and r.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("access, scope", [("public", "public"), ("members", "private")])
def test_hashed_theme_files_are_kept_by_the_browser(monkeypatch, guide, db, access, scope):
    (guide / "assets").mkdir()
    (guide / "assets" / "main.66234c7e.min.css").write_text("a{}")
    (guide / "assets" / "favicon.png").write_text("x")
    monkeypatch.setattr(get_config(), "docs_access", access)
    with app_client(monkeypatch, "/docs") as c:
        if access == "members":
            make_user(db, "ann")
            login(c, "ann")
        r = c.get("/docs/assets/main.66234c7e.min.css")
        assert r.headers["cache-control"] == f"{scope}, max-age=31536000, immutable"
        # A file without a hash in its name can change under the same name.
        assert (
            c.get("/docs/assets/favicon.png").headers["cache-control"] != r.headers["cache-control"]
        )


def test_docs_access_is_public_or_members():
    assert Config().docs_access == "public"
    assert Config(docs_access="members").docs_access == "members"
    with pytest.raises(ValidationError):
        Config(docs_access="staff")
