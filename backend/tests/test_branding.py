"""Milestone 2.6: branding settings, image uploads, media serving, env seeding."""

import base64
import json

import pytest

from enc0re.branding import ImageRejected, seed_from_env, sniff
from enc0re.config import get_config
from enc0re.settings import get_setting
from tests.conftest import login, make_user

# 1x1 transparent PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'


@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(get_config(), "media_dir", str(tmp_path / "media"))
    return tmp_path / "media"


@pytest.fixture
def manager(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")


def upload(client, kind, data):
    return client.put(
        f"/api/branding/{kind}", content=data, headers={"Content-Type": "application/octet-stream"}
    )


def test_public_defaults_follow_group_name(client, db, manager):
    client.patch("/api/group", json={"name": "Night Owls"})
    client.cookies.clear()
    b = client.get("/api/branding").json()  # no login needed
    assert b == {
        "site_name": "Night Owls",
        "logo_url": None,
        "favicon_url": None,
        "background_url": None,
        "docs_url": None,
        "palette": {"light": {}, "dark": {}},
        "default_scheme": "dark",
        "themes": [{"id": None, "name": "Default", "css_url": None}],
        "default_theme_id": None,
        "site_css_url": None,
        "personal_css": True,
        "seasonal": "off",
    }


def test_site_name_and_palette(client, db, manager):
    r = client.patch(
        "/api/branding",
        json={"site_name": "  Owl Encodes ", "palette": {"light": {"accent": "#123abc"}}},
    )
    assert r.status_code == 200
    assert r.json()["site_name"] == "Owl Encodes"
    assert r.json()["palette"] == {"light": {"accent": "#123abc"}, "dark": {}}

    bad = client.patch("/api/branding", json={"palette": {"light": {"accent": "red;}"}}})
    assert bad.status_code == 422
    unknown = client.patch("/api/branding", json={"palette": {"dark": {"font": "#fff"}}})
    assert unknown.status_code == 422

    reset = client.patch("/api/branding", json={"site_name": None, "palette": None}).json()
    assert reset["site_name"] == "Enc0re" and reset["palette"] == {"light": {}, "dark": {}}


def test_surface_tiers_and_default_scheme(client, db, manager):
    palette = {
        "dark": {"raised": "#2b2b2b", "row": "#282828", "input": "#1e1e1e", "subtle": "#999"}
    }
    r = client.patch("/api/branding", json={"palette": palette, "default_scheme": "system"})
    assert r.status_code == 200
    assert r.json()["palette"]["dark"] == palette["dark"]
    assert r.json()["default_scheme"] == "system"

    assert client.patch("/api/branding", json={"default_scheme": "sepia"}).status_code == 422
    reset = client.patch("/api/branding", json={"default_scheme": None}).json()
    assert reset["default_scheme"] == "dark"


@pytest.mark.parametrize("kind", ["logo", "favicon", "background"])
def test_image_upload_serve_replace_delete(client, db, manager, media, kind):
    url_key = f"{kind}_url"
    r = upload(client, kind, PNG)
    assert r.status_code == 200, r.text
    url = r.json()[url_key]
    assert url.startswith(f"/media/{kind}-") and url.endswith(".png")

    served = client.get(url)
    assert served.status_code == 200 and served.content == PNG
    assert served.headers["content-type"] == "image/png"
    assert "sandbox" in served.headers["content-security-policy"]
    assert "immutable" in served.headers["cache-control"]

    svg_url = upload(client, kind, SVG).json()[url_key]
    assert svg_url.endswith(".svg")
    assert client.get(url).status_code == 404  # old file removed
    assert client.get(svg_url).headers["content-type"].startswith("image/svg+xml")

    assert client.delete(f"/api/branding/{kind}").json()[url_key] is None
    assert list(media.iterdir()) == []


def test_upload_limits_and_permissions(client, db, manager):
    assert upload(client, "favicon", b"\x00\x00\x01\x00" + b"x" * 200 * 1024).status_code == 413
    assert upload(client, "logo", b"").status_code == 422
    assert upload(client, "logo", b"GIF-not-really").status_code == 422
    assert upload(client, "banner", PNG).status_code == 422
    # A background may be a photo: larger than a logo may be.
    big_png = PNG + b"\x00" * 1024 * 1024
    assert upload(client, "logo", big_png).status_code == 413
    assert upload(client, "background", big_png).status_code == 200

    client.cookies.clear()
    make_user(db, "ann")
    login(client, "ann")
    assert upload(client, "logo", PNG).status_code == 403
    assert client.patch("/api/branding", json={"site_name": "x"}).status_code == 403


@pytest.mark.parametrize(
    "svg",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><rect/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink">'
        b'<image x:href="https://evil.example/x.png"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>',
        b"<svg xmlns='http://www.w3.org/2000/svg'><style>@import url(https://e.example/a.css)</style></svg>",
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>',
        b"<svg><unclosed></svg>",
        b'<?xml version="1.0"?><html><svg/></html>',
    ],
)
def test_hostile_svgs_are_rejected(svg):
    with pytest.raises(ImageRejected):
        sniff(svg)


def test_safe_svg_with_internal_reference_is_accepted():
    svg = (
        b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" '
        b'xmlns:xlink="http://www.w3.org/1999/xlink"><defs><rect id="r" width="1" height="1"/>'
        b'</defs><use xlink:href="#r"/></svg>'
    )
    assert sniff(svg) == "svg"


def test_media_route_only_serves_generated_names(client):
    for name in ("../pyproject.toml", "logo.png", "logo-zzzz.png", "x-0123456789abcdef.png"):
        assert client.get(f"/media/{name}").status_code == 404


def test_env_seed_applies_once(db, tmp_path, monkeypatch):
    logo = tmp_path / "logo.png"
    logo.write_bytes(PNG)
    cfg = get_config()
    monkeypatch.setattr(cfg, "branding_site_name", "Seeded")
    monkeypatch.setattr(cfg, "branding_palette", json.dumps({"dark": {"accent": "#abcdef"}}))
    monkeypatch.setattr(cfg, "branding_logo_file", str(logo))

    assert seed_from_env(db) == ["site_name", "palette", "logo"]
    db.commit()
    assert get_setting(db, "branding.site_name") == "Seeded"
    assert get_setting(db, "branding.palette")["dark"] == {"accent": "#abcdef"}

    # A manager's later change wins: seeding never overwrites a stored value,
    # including an explicit reset to the default (a stored null).
    from enc0re.settings import set_setting

    set_setting(db, "branding.site_name", None)
    db.commit()
    assert seed_from_env(db) == []
    assert get_setting(db, "branding.site_name") is None


def test_favicon_address_follows_the_upload(client, db, manager):
    """index.html links /api/branding/favicon so the tab never shows the built-in icon first."""
    r = client.get("/api/branding/favicon", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/favicon.svg"
    assert r.headers["cache-control"] == "no-cache"
    url = upload(client, "favicon", PNG).json()["favicon_url"]
    client.cookies.clear()  # public, like the sign-in page
    r = client.get("/api/branding/favicon", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == url
