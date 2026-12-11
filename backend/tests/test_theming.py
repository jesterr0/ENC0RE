"""Step 7.1: the CSS checker, themes, site and personal CSS, assets, stylesheet serving."""

import pytest
from fastapi.testclient import TestClient

from enc0re.config import get_config
from enc0re.css import CssRejected, check_css, palette_css
from tests.conftest import login, make_user

ASSET = "/media/asset-0123456789abcdef.woff2"
WOFF2 = b"wOF2" + b"\x00" * 60


@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(get_config(), "media_dir", str(tmp_path / "media"))
    return tmp_path / "media"


@pytest.fixture
def manager(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")


# ---------------------------------------------------------------- the checker


@pytest.mark.parametrize(
    "css",
    [
        "",
        "body { color: red }",
        "@media (min-width: 40rem) { .card { padding: 1rem } }",
        "a { & b { color: red } }",
        f"@font-face {{ font-family: X; src: url({ASSET}) format('woff2') }}",
        f"body {{ background: url('{ASSET}') }}",
        "body { background: url(data:image/png;base64,AAAA) }",
        "rect { filter: url(#blur) }",
        f"body {{ background: image-set('{ASSET}' 1x) }}",
        "@layer base { :root { --accent-dark: #4a7 } }",
    ],
)
def test_allowed_css(css):
    assert check_css(css) == css


@pytest.mark.parametrize(
    "css, reason",
    [
        ("body { background: url(https://elsewhere.example/a.png) }", "not allowed"),
        ("body { background: url('//elsewhere.example/a.png') }", "not allowed"),
        ("body { background: url(http://elsewhere.example/a.png) }", "not allowed"),
        # CSS escapes spell url( and @import; the tokenizer undoes them.
        (r"body { background: \75 rl(https://elsewhere.example/a) }", "not allowed"),
        ("@import 'https://elsewhere.example/x.css';", "@import"),
        (r"@\69mport 'x.css';", "@import"),
        ("@namespace svg url(http://www.w3.org/2000/svg);", "@namespace"),
        ("body { background: image-set('https://elsewhere.example/a.png' 1x) }", "not allowed"),
        ("body { background: -webkit-image-set('//e.example/a.png' 1x) }", "not allowed"),
        ("a { & b { background: url(https://elsewhere.example/a) } }", "not allowed"),
        ("@media print { a { background: url(https://e.example/a) } }", "not allowed"),
        ("@font-face { src: url(https://e.example/f.woff2) }", "not allowed"),
        ("body { background: src('https://e.example/a') }", "not allowed"),
        # Anything but an uploaded file: other paths on this site, traversal, relative.
        ("body { background: url(/api/session) }", "not allowed"),
        ("body { background: url(/media/../api/session) }", "not allowed"),
        ("body { background: url(asset-0123456789abcdef.png) }", "not allowed"),
        ("body { background: url(a b) }", "bad URL"),
        ("x" * (100 * 1024 + 1), "100 KB"),
    ],
)
def test_rejected_css(css, reason):
    with pytest.raises(CssRejected, match=reason):
        check_css(css)


def test_palette_css():
    assert palette_css(None) == ""
    assert palette_css({"light": {"bg": "#fff"}, "dark": {"button": "#4a7"}}) == (
        ":root {\n  --bg-light: #fff;\n  --button-dark: #4a7;\n}\n"
    )


def test_palette_css_buttons_follow_an_older_accent():
    # Saved before buttons had their own tokens: the buttons stay in the accent.
    assert palette_css({"light": {}, "dark": {"accent": "#4a7"}}) == (
        ":root {\n  --accent-dark: #4a7;\n"
        "  --button-dark: var(--accent-dark);\n  --button-text-dark: var(--accent-text-dark);\n}\n"
    )
    # Any button token set: no fallback.
    css = palette_css({"dark": {"accent-text": "#000", "button-text": "#fff"}})
    assert "var(" not in css


# ---------------------------------------------------------------- themes


def themes(client):
    return client.get("/api/branding").json()["themes"]


def test_theme_lifecycle(client, db, manager):
    r = client.post(
        "/api/theming/themes",
        json={"name": " Forest ", "palette": {"dark": {"accent": "#4a7"}}, "css": "h1{color:red}"},
    )
    assert r.status_code == 201, r.text
    forest = r.json()
    assert forest["name"] == "Forest"

    assert client.post("/api/theming/themes", json={"name": "forest"}).status_code == 409
    assert client.post("/api/theming/themes", json={"name": "default"}).status_code == 409
    bad = client.post("/api/theming/themes", json={"name": "X", "css": "@import 'a.css';"})
    assert bad.status_code == 422 and "@import" in bad.json()["detail"]

    listed = themes(client)
    assert [t["name"] for t in listed] == ["Default", "Forest"]
    url = listed[1]["css_url"]
    sheet = client.get(url)
    assert sheet.status_code == 200
    assert sheet.headers["content-type"].startswith("text/css")
    assert "immutable" in sheet.headers["cache-control"]
    assert sheet.text.startswith(":root {\n  --accent-dark: #4a7;\n")
    assert sheet.text.endswith("}\n\nh1{color:red}")

    # An edit changes the URL; the old one stops resolving.
    r = client.patch(f"/api/theming/themes/{forest['id']}", json={"css": "h1{color:blue}"})
    assert r.status_code == 200
    new_url = themes(client)[1]["css_url"]
    assert new_url != url
    assert client.get(url).status_code == 404
    assert client.get(new_url).text.endswith("h1{color:blue}")

    # Default theme, then delete: the default falls back to the built-in one.
    r = client.patch("/api/theming", json={"default_theme_id": forest["id"]})
    assert r.json()["default_theme_id"] == forest["id"]
    assert client.get("/api/branding").json()["default_theme_id"] == forest["id"]
    assert client.delete(f"/api/theming/themes/{forest['id']}").status_code == 204
    assert client.get("/api/branding").json()["default_theme_id"] is None
    assert client.get(new_url).status_code == 404
    assert client.patch("/api/theming", json={"default_theme_id": 999}).status_code == 404


def test_builtin_theme_uses_branding_palette(client, db, manager):
    assert themes(client)[0]["css_url"] is None
    client.patch("/api/branding", json={"palette": {"dark": {"accent": "#123456"}}})
    url = themes(client)[0]["css_url"]
    assert url.startswith("/media/css/theme-default-")
    assert "--accent-dark: #123456;" in client.get(url).text


def test_site_css(client, db, manager):
    r = client.patch("/api/theming", json={"site_css": "  body { margin: 0 }\r\n"})
    assert r.json()["site_css"] == "body { margin: 0 }"
    url = client.get("/api/branding").json()["site_css_url"]
    assert client.get(url).text == "body { margin: 0 }"
    bad = client.patch("/api/theming", json={"site_css": "a{background:url(//x.example/a)}"})
    assert bad.status_code == 422
    client.patch("/api/theming", json={"site_css": ""})
    assert client.get("/api/branding").json()["site_css_url"] is None
    assert client.get(url).status_code == 404


def test_members_cannot_manage_themes(client, db):
    make_user(db, "pat")
    login(client, "pat")
    assert client.get("/api/theming").status_code == 403
    assert client.patch("/api/theming", json={"site_css": "a{}"}).status_code == 403
    assert client.post("/api/theming/themes", json={"name": "X"}).status_code == 403
    assert client.post("/api/theming/assets", content=WOFF2).status_code == 403


def test_unknown_stylesheets_404(client, db):
    for name in ("site-default-0123456789abcdef.css", "theme-7-0123456789abcdef.css", "x.css"):
        assert client.get(f"/media/css/{name}").status_code == 404


# ---------------------------------------------------------------- members


def test_member_appearance(client, db, manager):
    forest = client.post("/api/theming/themes", json={"name": "Forest"}).json()
    client.cookies.clear()
    make_user(db, "pat")
    me = login(client, "pat")
    assert me["appearance"] == {
        "theme_id": None,
        "color_scheme": None,
        "css_url": None,
        "seasonal_effects": True,
        "time_zone": None,
        "date_format": None,
    }

    r = client.patch(
        "/api/account/appearance",
        json={"theme_id": forest["id"], "color_scheme": "light", "custom_css": "h1{color:red}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["custom_css"] == "h1{color:red}"
    session = client.get("/api/session").json()["appearance"]
    assert session["theme_id"] == forest["id"] and session["color_scheme"] == "light"
    css = client.get(session["css_url"])
    assert css.text == "h1{color:red}"
    assert css.headers["cache-control"] == "private, no-store"
    with TestClient(client.app) as visitor:
        assert visitor.get(session["css_url"]).status_code == 404

    assert client.patch("/api/account/appearance", json={"theme_id": 999}).status_code == 404
    assert client.patch("/api/account/appearance", json={"color_scheme": "blue"}).status_code == 422
    bad = client.patch("/api/account/appearance", json={"custom_css": "@import 'x';"})
    assert bad.status_code == 422

    # The built-in theme, even though the site default could be another.
    r = client.patch("/api/account/appearance", json={"theme_id": 0})
    assert r.status_code == 200 and r.json()["theme_id"] == 0
    assert client.get("/api/session").json()["appearance"]["theme_id"] == 0

    # Back to the site defaults.
    r = client.patch("/api/account/appearance", json={"theme_id": None, "color_scheme": None})
    assert r.json()["theme_id"] is None and r.json()["color_scheme"] is None


def test_personal_css_can_be_turned_off(client, db, manager):
    make_user(db, "pat")
    client.cookies.clear()
    login(client, "pat")
    client.patch("/api/account/appearance", json={"custom_css": "h1{color:red}"})
    url = client.get("/api/session").json()["appearance"]["css_url"]

    client.cookies.clear()
    login(client, "boss")
    client.patch("/api/theming", json={"personal_css": False})
    client.cookies.clear()
    login(client, "pat")
    assert client.get("/api/session").json()["appearance"]["css_url"] is None
    assert client.get(url).status_code == 404
    r = client.patch("/api/account/appearance", json={"custom_css": "h1{color:blue}"})
    assert r.status_code == 409
    # Clearing it is still allowed.
    assert client.patch("/api/account/appearance", json={"custom_css": ""}).status_code == 200


def test_deleted_theme_resets_members(client, db, manager):
    from enc0re.models import User

    r = client.post("/api/theming/themes", json={"name": "Forest"})
    assert r.status_code == 201, r.text
    forest = r.json()
    pat = make_user(db, "pat")
    pat.theme_id = forest["id"]
    db.commit()
    client.delete(f"/api/theming/themes/{forest['id']}")
    db.expire_all()
    assert db.get(User, pat.id).theme_id is None


# ---------------------------------------------------------------- assets


def test_assets(client, db, manager, media):
    r = client.post("/api/theming/assets?label=Body font", content=WOFF2)
    assert r.status_code == 201, r.text
    asset = r.json()
    assert asset["label"] == "Body font" and asset["file"].endswith(".woff2")
    served = client.get(asset["url"])
    assert served.headers["content-type"] == "font/woff2"
    assert served.content == WOFF2

    # CSS can use it.
    css = f"@font-face {{ font-family: Body; src: url({asset['url']}) }}"
    assert client.patch("/api/theming", json={"site_css": css}).status_code == 200
    assert client.get("/api/theming").json()["assets"] == [asset]

    # The same bytes again replace the entry instead of adding one.
    client.post("/api/theming/assets?label=Again", content=WOFF2)
    assert [a["label"] for a in client.get("/api/theming").json()["assets"]] == ["Again"]

    assert client.delete(f"/api/theming/assets/{asset['file']}").status_code == 204
    assert client.get(asset["url"]).status_code == 404
    assert not (media / asset["file"]).exists()
    assert client.delete(f"/api/theming/assets/{asset['file']}").status_code == 404


def test_rejected_assets(client, db, manager):
    r = client.post("/api/theming/assets", content=b"hello")
    assert r.status_code == 422 and "WOFF2" in r.json()["detail"]
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    r = client.post("/api/theming/assets", content=svg)
    assert r.status_code == 422 and "script" in r.json()["detail"]
    big = b"wOF2" + b"\x00" * (1024 * 1024)
    assert client.post("/api/theming/assets", content=big).status_code == 413


def test_check_css_endpoint(client, db):
    assert client.post("/api/theming/check-css", json={"css": "a{}"}).status_code in (401, 403)
    make_user(db, "pat")
    login(client, "pat")
    assert client.post("/api/theming/check-css", json={"css": "a{color:red}"}).status_code == 204
    r = client.post("/api/theming/check-css", json={"css": "@import 'x';"})
    assert r.status_code == 422 and "@import" in r.json()["detail"]


# ---------------------------------------------------------------- seasonal effects


def test_seasonal_setting_is_public_and_admin_only(client, db, manager):
    assert client.get("/api/branding").json()["seasonal"] == "off"
    r = client.patch("/api/theming", json={"seasonal": "auto"})
    assert r.status_code == 200 and r.json()["seasonal"] == "auto"
    assert client.patch("/api/theming", json={"seasonal": "rain"}).status_code == 422
    client.cookies.clear()
    assert client.get("/api/branding").json()["seasonal"] == "auto"
    make_user(db, "ann")
    login(client, "ann")
    assert client.patch("/api/theming", json={"seasonal": "off"}).status_code == 403


def test_member_turns_seasonal_effects_off(client, db):
    make_user(db, "ann")
    login(client, "ann")
    assert client.get("/api/account/appearance").json()["seasonal_effects"] is True
    r = client.patch("/api/account/appearance", json={"seasonal_effects": False})
    assert r.status_code == 200 and r.json()["seasonal_effects"] is False
    assert client.get("/api/session").json()["appearance"]["seasonal_effects"] is False


def test_member_time_zone(client, manager):
    path = "/api/account/appearance"
    assert client.get(path).json()["time_zone"] is None
    saved = client.patch(path, json={"time_zone": "America/New_York"})
    assert saved.status_code == 200
    assert saved.json()["time_zone"] == "America/New_York"
    assert client.patch(path, json={"color_scheme": "light"}).status_code == 200
    assert client.patch(path, json={"time_zone": "+05:00"}).status_code == 422
    assert client.get("/api/session").json()["appearance"]["time_zone"] == "America/New_York"
    assert client.patch(path, json={"time_zone": None}).json()["time_zone"] is None
    assert client.get("/api/session").json()["appearance"]["time_zone"] is None


def test_member_date_format(client, manager):
    path = "/api/account/appearance"
    assert client.get(path).json()["date_format"] is None
    saved = client.patch(path, json={"date_format": "ymd", "time_zone": "America/New_York"})
    assert saved.status_code == 200
    assert saved.json()["date_format"] == "ymd"
    assert client.patch(path, json={"date_format": "invalid"}).status_code == 422
    assert client.get("/api/session").json()["appearance"]["date_format"] == "ymd"
    cleared = client.patch(path, json={"date_format": None}).json()
    assert cleared["date_format"] is None
    assert cleared["time_zone"] == "America/New_York"
