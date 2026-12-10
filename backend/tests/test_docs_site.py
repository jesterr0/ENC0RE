"""The user guide served at ENC0RE_DOCS_PATH (enc0re.web.docs_site)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from enc0re.config import Config, get_config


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
    with app_client(monkeypatch, "/docs") as c:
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
