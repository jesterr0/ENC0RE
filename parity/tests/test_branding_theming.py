"""Branding, themes, site and personal CSS, assets and appearance (from
backend/tests/test_branding.py, test_theming.py and test_css.py)."""

import json
import re

import pytest

from conftest import MEDIA_DIR, answer, eventually, login, make_user
from test_labels_blocks import activity, as_user

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><rect width="1" height="1"/></svg>'
WOFF2 = b"wOF2" + b"\x00" * 32
ASSET = "/media/asset-0123456789abcdef.png"


@pytest.fixture
def snapshot(snapshot):
    """Stylesheet URLs carry user and theme IDs, which differ between runs."""
    def check(label, value):
        text = re.sub(r"/(user|theme)-\d+-", r"/\1-<id>-", json.dumps(value))
        snapshot(label, json.loads(text))
    return check


@pytest.fixture
def people(db):
    return {name: make_user(db, name, role) for name, role in
            [("ann", "member"), ("boss", "manager"), ("root", "admin")]}


# ---------------------------------------------------------------- CSS checks

CSS = [
    "", "   ", "a { color: red }", "a{}b{}", "a { color: red", "a", "a ) {}", "}", "a { b: ] }",
    "@import 'x.css';", "@IMPORT url(x.css);", "@namespace svg url(http://www.w3.org/2000/svg);",
    "a { @import x }", "@media (min-width: 1px) { a { color: red } }", "@media screen",
    "@font-face { src: url(/media/asset-0123456789abcdef.woff2) }",
    f"a {{ background: url({ASSET}) }}", f"a {{ background: url('{ASSET}') }}",
    f"a {{ background: url( \"{ASSET}\" ) }}", "a { background: url(#f) }", "a { filter: url('#f') }",
    "a { background: url(data:image/png;base64,AAAA) }", "a { background: url(DATA:x) }",
    "a { background: url(http://evil/x) }", "a { background: url('//evil/x') }",
    "a {}\n  b { background: url(https://x/y) }", "a { b: \\75 rl(http://x) }", "a { b: u\\72l(http://x) }",
    "a { b: url(http://x }", "a { b: url(a b) }", "a { b: url(a\"b) }", "a { b: url( ) }", "a { b: url(",
    "a { b: src(x) }", "a { b: src() }", "a { b: src('http://x') }", f"a {{ b: src('{ASSET}') format('woff2') }}",
    "a { b: image-set('x.png' 1x) }", f"a {{ b: image-set('{ASSET}' 1x, \"{ASSET}\" 2x) }}",
    "a { b: -webkit-image-set(url(x) 1x) }", "a { b: cross-fade('a', 'b') }", "a { b: image('http://x') }",
    "a { b: calc(url(http://x)) }", "a { b: var(--x, url(http://y)) }", "a { b: 'x\n' }", "a { b: 'x",
    "a { b: \"x\\\ny\" }", "/* url(http://x) */ a {}", "a { /* @import */ }", "a /* unclosed",
    "<!-- a {} -->", "a { content: '\\'' }", "a { b: url(\\'x) }", "a { --x: { url(http://x) } }",
    "a[href^='http'] { color: red }", "a { b: U+0025-00FF; c: u+4?? }", "a { b: 1e3px 50% .5em -1 +2 }",
    "#id.class > a ~ b | c || d { }", "a { b: #fff }", "\ufeffa { }", "a\r\n{\r\nb: url(http://x)\r\n}",
    "a\x0c{ b: url(http://x) }", "é { b: url(ftp://x) }", "a { b: url(  /media/logo-0123456789abcdef.svg  ) }",
    "a { b: url(/media/avatar-0123456789abcdef.png) }", "a { b: url(/media/asset-0123456789ABCDEF.png) }",
    "@import", "@", "a { @ }", "a { b: @import }", "@charset 'utf-8'; a {}", "a;b{}", "a { } ;",
]


def test_check_css(client, db, people, snapshot):
    with as_user(client, "ann") as ann:
        for i, css in enumerate(CSS):
            snapshot(f"{i} {css!r}", answer(ann.post("/api/theming/check-css", json={"css": css})))
        snapshot("too large", answer(ann.post("/api/theming/check-css", json={"css": "a{}" * 40000})))
        snapshot("nul", answer(ann.post("/api/theming/check-css", json={"css": "a\x00{}"})))
        snapshot("missing", answer(ann.post("/api/theming/check-css", json={})))
        snapshot("not a string", answer(ann.post("/api/theming/check-css", json={"css": 5})))
    with client.browser(same_address=False) as anon:
        snapshot("anon", answer(anon.post("/api/theming/check-css", json={"css": ""}, headers={"X-CSRF-Token": "x"})))


# ---------------------------------------------------------------- branding


def test_branding(client, db, people, snapshot):
    with client.browser(same_address=False) as anon:
        snapshot("public", answer(anon.get("/api/branding")))
        favicon = anon.get("/api/branding/favicon", follow_redirects=False)
        snapshot("favicon default", [favicon.status_code, favicon.headers["location"], favicon.headers["cache-control"]])
    with as_user(client, "boss") as boss:
        snapshot("manager", answer(boss.patch("/api/branding", json={"site_name": "x"})))
        snapshot("manager upload", answer(boss.put("/api/branding/logo", content=PNG)))
    login(client, "root")
    for label, body in {
        "invalid": {"site_name": "x" * 101, "default_scheme": "blue", "palette": {
            "light": {"bg": "red", "nope": "#fff", "text": 5}, "dark": []}},
        "palette type": {"palette": "x"},
        "set": {"site_name": "  Encoders  ", "default_scheme": "system",
                "palette": {"light": {"accent": "#ABC", "bg": "#000000"}, "dark": {"button": "#123456"}}},
        "same": {"site_name": "Encoders"},
        "blank name": {"site_name": "   "},
        "reset": {"site_name": None, "palette": None, "default_scheme": None},
    }.items():
        snapshot(f"patch {label}", answer(client.patch("/api/branding", json=body)))
    db.execute("INSERT INTO instance_setting (key, value) VALUES ('group.name', '\"The Group\"')")
    snapshot("group name", answer(client.get("/api/branding"))[1]["site_name"])
    for label, (kind, data) in {
        "logo": ("logo", PNG), "favicon": ("favicon", SVG), "empty": ("background", b""),
        "text": ("logo", b"hello"), "too large": ("favicon", PNG + b"\x00" * (128 * 1024)),
        "bad kind": ("banner", PNG), "script svg": ("logo", SVG.replace(b"<rect", b"<script/><rect")),
        "handler svg": ("logo", SVG.replace(b"<rect", b'<rect onclick="x()"')),
        "link svg": ("logo", SVG.replace(b"<rect", b'<use href="http://x/y"/><rect')),
        "local link svg": ("logo", SVG.replace(b"<rect", b'<use href=" #a"/><rect')),
        "xlink svg": ("logo", SVG.replace(b'<svg ', b'<svg xmlns:xlink="http://www.w3.org/1999/xlink" ')
                      .replace(b"<rect", b'<use xlink:href="data:x"/><rect')),
        "style svg": ("logo", SVG.replace(b"<rect", b"<style>a { background: url(x) }</style><rect")),
        "foreign svg": ("logo", SVG.replace(b"<rect", b"<foreignObject/><rect")),
        "doctype svg": ("logo", b"<?xml version='1.0'?><!DOCTYPE svg><svg/>"),
        "not svg root": ("logo", b"<!-- x --><html><svg/></html>"),
        "png again": ("logo", PNG + b"\x01"),
    }.items():
        snapshot(f"upload {label}", answer(client.put(f"/api/branding/{kind}", content=data)))
    logo = db.execute("SELECT value FROM instance_setting WHERE key = 'branding.logo'").fetchone()[0]
    snapshot("logo file", (MEDIA_DIR / logo).exists())
    snapshot("old logo gone", eventually(lambda: len(list(MEDIA_DIR.glob("logo-*"))) == 1))
    favicon = client.get("/api/branding/favicon", follow_redirects=False)
    snapshot("favicon", [favicon.status_code, favicon.headers["location"].split("-")[0]])
    snapshot("get logo", answer(client.get("/api/branding/logo")))
    snapshot("remove", answer(client.delete("/api/branding/logo")))
    snapshot("remove again", answer(client.delete("/api/branding/logo")))
    snapshot("remove bad kind", answer(client.delete("/api/branding/banner")))
    snapshot("logo removed", eventually(lambda: not list(MEDIA_DIR.glob("logo-*"))))
    snapshot("activity", activity(db))


# ---------------------------------------------------------------- themes


def test_themes_and_site_css(client, db, people, snapshot):
    with as_user(client, "boss") as boss:
        snapshot("manager", answer(boss.get("/api/theming")))
    login(client, "root")
    snapshot("empty", answer(client.get("/api/theming")))
    for label, body in {
        "create": {"name": "  Night  ", "palette": {"dark": {"bg": "#000"}}, "css": "a { color: red }"},
        "plain": {"name": "Plain"},
        "clash": {"name": "night"},
        "default": {"name": "DEFAULT"},
        "blank": {"name": "  "},
        "invalid": {"name": "", "palette": {"light": {"bg": "x"}}, "css": 4},
        "null palette": {"name": "N", "palette": None},
        "bad css": {"name": "Bad", "css": "@import 'x';"},
        "long name": {"name": "x" * 65},
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/theming/themes", json=body)))
    ids = {n: i for i, n in db.execute("SELECT id, name FROM theme")}
    night = ids["Night"]
    for label, body in {
        "rename": {"name": "Midnight"},
        "clash": {"name": "PLAIN"},
        "palette": {"palette": {"light": {"accent": "#fff"}}},
        "css": {"css": "b { color: blue }"},
        "bad css": {"css": "a { b: url(http://x) }"},
        "nulls": {"name": None, "palette": None, "css": None},
        "same": {"name": "Midnight"},
    }.items():
        snapshot(f"edit {label}", answer(client.patch(f"/api/theming/themes/{night}", json=body)))
    snapshot("edit missing", answer(client.patch("/api/theming/themes/999999", json={})))
    snapshot("edit invalid missing", answer(client.patch("/api/theming/themes/999999", json={"name": ""})))
    for label, body in {
        "invalid": {"site_css": 5, "personal_css": "maybe", "default_theme_id": "x", "seasonal": "rain"},
        "set": {"site_css": "  a { color: red }  ", "personal_css": "no", "default_theme_id": night, "seasonal": "snow"},
        "bad css": {"site_css": "@import 'x';"},
        "missing theme": {"default_theme_id": 999999},
        "nulls": {"site_css": None, "personal_css": None, "seasonal": None},
        "builtin": {"default_theme_id": None, "personal_css": 1},
    }.items():
        snapshot(f"theming {label}", answer(client.patch("/api/theming", json=body)))
    client.patch("/api/theming", json={"default_theme_id": ids["Plain"], "site_css": "a{}"})
    with client.browser(same_address=False) as anon:
        public = anon.get("/api/branding").json()
        # The default by name: theme ids depend on what earlier tests created.
        default = [t["name"] for t in public["themes"] if t["id"] == public["default_theme_id"]]
        snapshot("public themes", [public["themes"], default, public["site_css_url"]])
        for theme in public["themes"]:
            if theme["css_url"]:
                r = anon.get(theme["css_url"])
                snapshot(f"css {theme['name']}", [r.status_code, r.headers.get("content-type"),
                                                   r.headers.get("cache-control"), r.text])
        r = anon.get(public["site_css_url"])
        snapshot("site css", [r.status_code, r.headers.get("cache-control"), r.text])
        stale = public["site_css_url"].replace(public["site_css_url"][-20:-4], "0" * 16)
        snapshot("stale", answer(anon.get(stale)))
        snapshot("bad name", answer(anon.get("/media/css/other-default-0123456789abcdef.css")))
    snapshot("delete", answer(client.delete(f"/api/theming/themes/{ids['Plain']}")))
    snapshot("delete again", answer(client.delete(f"/api/theming/themes/{ids['Plain']}")))
    snapshot("after", answer(client.get("/api/theming")))
    snapshot("activity", activity(db))


def test_assets(client, db, people, snapshot):
    login(client, "root")
    for label, (data, params) in {
        "png": (PNG, {"label": "  Logo picture  "}),
        "font": (WOFF2, {}),
        "same again": (PNG, {"label": "renamed"}),
        "svg": (SVG, {"label": "x" * 150}),
        "bad svg": (SVG.replace(b"<rect", b"<script/><rect"), {}),
        "unknown": (b"hello", {}),
        "empty": (b"", {}),
        "too large": (PNG + b"\x00" * (1024 * 1024), {}),
        "long label": (PNG, {"label": "x" * 201}),
    }.items():
        r = client.post("/api/theming/assets", params=params, content=data)
        snapshot(f"upload {label}", answer(r))
    files = [a["file"] for a in client.get("/api/theming").json()["assets"]]
    snapshot("assets", answer(client.get("/api/theming"))[1]["assets"])
    snapshot("delete", answer(client.delete(f"/api/theming/assets/{files[0]}")))
    snapshot("delete again", answer(client.delete(f"/api/theming/assets/{files[0]}")))
    snapshot("file gone", eventually(lambda: not (MEDIA_DIR / files[0]).exists()))
    db.execute("UPDATE instance_setting SET value = (SELECT jsonb_agg(jsonb_build_object("
               "'file', 'asset-' || lpad(to_hex(n), 16, '0') || '.png', 'label', 'x', 'bytes', 1)) "
               "FROM generate_series(1, 50) n) WHERE key = 'branding.assets'")
    snapshot("full", answer(client.post("/api/theming/assets", content=PNG)))
    with as_user(client, "boss") as boss:
        snapshot("manager", answer(boss.post("/api/theming/assets", content=PNG)))
    snapshot("activity", activity(db))


def test_appearance(client, db, people, snapshot):
    theme = db.execute("INSERT INTO theme (name, css) VALUES ('Night', 'a{}') RETURNING id").fetchone()[0]
    login(client, "ann")
    snapshot("get", answer(client.get("/api/account/appearance")))
    for label, body in {
        "invalid": {"theme_id": "x", "color_scheme": "blue", "custom_css": 1, "seasonal_effects": "maybe",
                    "time_zone": "x" * 65, "date_format": "iso"},
        "zone": {"time_zone": "Mars/Base"},
        "set": {"theme_id": theme, "color_scheme": "light", "seasonal_effects": "off",
                "time_zone": "Europe/London", "date_format": "dmy", "custom_css": " a { color: red } "},
        "builtin": {"theme_id": 0},
        "missing theme": {"theme_id": 999999},
        "negative theme": {"theme_id": -1},
        "bad css": {"custom_css": "a { b: url(http://x) }"},
        "nulls": {"theme_id": None, "color_scheme": None, "time_zone": None, "date_format": None,
                  "seasonal_effects": None},
        "utc": {"time_zone": "UTC"},
    }.items():
        snapshot(f"patch {label}", answer(client.patch("/api/account/appearance", json=body)))
    url = client.get("/api/account/appearance").json()["css_url"]
    r = client.get(url)
    snapshot("own css", [r.status_code, r.headers.get("cache-control"), r.text])
    with as_user(client, "root") as root:
        r = root.get(url)
        snapshot("other css", [r.status_code, r.headers.get("cache-control")])
        root.patch("/api/theming", json={"personal_css": False})
    snapshot("personal off", answer(client.get("/api/account/appearance")))
    r = client.get(url)
    snapshot("own css off", [r.status_code, r.headers.get("cache-control")])
    snapshot("css when off", answer(client.patch("/api/account/appearance", json={"custom_css": "a { color: blue }"})))
    snapshot("clear when off", answer(client.patch("/api/account/appearance", json={"custom_css": ""})))
    with client.browser(same_address=False) as anon:
        snapshot("anon", answer(anon.get("/api/account/appearance")))
