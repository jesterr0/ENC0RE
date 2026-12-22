"""Files of the Tools module's releases, the plugin repository made of them, and
the read API's check of a release name."""

from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from conftest import MEDIA_DIR, login, make_user, set_setting

MANIFEST = """schema_version = 1
id = "{id}"
module = "one"
name = "One"
version = "{version}"
api_version = 3
summary = "What it does"
author = "Ann"
homepage = "https://example.com/one"
min_app = "2.1.0"
"""


def plugin(version="1.0.0", plugin_id="example.one", app="nfoforge", extra=(), folder="one/") -> bytes:
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{folder}{app}-plugin.toml", MANIFEST.format(id=plugin_id, version=version))
        for name in ("one/one.py", *extra):
            z.writestr(name, "x = 1\n")
    return raw.getvalue()


def stored() -> set[str]:
    folder = MEDIA_DIR / "files"
    return {p.name for p in folder.iterdir()} if folder.is_dir() else set()


@pytest.fixture
def people(db):
    set_setting(db, "tools.enabled", True)
    set_setting(db, "group.name", "The Group")
    return {name: make_user(db, name, role) for name, role in
            [("ann", "member"), ("bob", "member"), ("boss", "manager")]}


@pytest.fixture
def boss(client, people):
    login(client, "boss")
    return client


def new_tool(boss, name="One") -> int:
    return boss.post("/api/tools", json={"name": name}).json()["id"]


def upload(boss, tool, data, name="one-1.0.0.zip"):
    return boss.post(f"/api/tools/{tool}/files", params={"name": name}, content=data)


def publish(boss, tool, version, *files, **more):
    ids = [upload(boss, tool, data, name).json()["id"] for name, data in files]
    return boss.post(f"/api/tools/{tool}/releases",
                     json={"version": version, "changelog": f"What {version} changed", "file_ids": ids, **more})


def token(client, name, scope="read"):
    """A member's token, as (browser, bearer headers)."""
    b = client.browser(same_address=False)
    login(b, name)
    made = b.post("/api/account/tokens", json={"name": "nfoforge", "scope": scope}).json()
    return b, {"Authorization": f"Bearer {made['token']}"}


def test_a_plugin_repository_from_upload_to_revocation(boss, db, people):
    tool = new_tool(boss)
    data = plugin()
    up = upload(boss, tool, data)
    assert up.status_code == 201, up.text
    file = up.json()
    assert file["sha256"] == hashlib.sha256(data).hexdigest() and file["size"] == len(data)
    assert file["plugin"]["app"] == "nfoforge" and file["plugin"]["version"] == "1.0.0"
    browser, bearer = token(boss, "ann")
    index = "/api/v1/plugins.json"
    # not published yet: nobody can fetch it
    assert boss.get(index, headers=bearer).json() == {"schema": 1, "name": "The Group", "plugins": []}
    assert boss.get(f"/api/tools/files/{file['id']}").status_code == 404
    assert boss.get(f"/api/v1/files/{file['id']}/x", headers=bearer).status_code == 404

    done = boss.post(f"/api/tools/{tool}/releases",
                     json={"version": "1.0.0", "changelog": "First", "file_ids": [file["id"]]})
    assert done.status_code == 201, done.text
    windows, linux = "one/a.cp313-win_amd64.pyd", "one/a.cpython-313-x86_64-linux-gnu.so"
    done = publish(boss, tool, "v1.1.0", ("one 1.1 win.zip", plugin("1.1.0", extra=[windows])),
                   ("one-1.1-linux.zip", plugin("1.1.0", extra=[linux])), ("notes.txt", b"hello"))
    assert done.status_code == 201, done.text

    [listed] = boss.get(index, headers=bearer).json()["plugins"]
    assert (listed["app"], listed["id"], listed["name"]) == ("nfoforge", "example.one", "One")
    newest, first = listed["versions"]
    assert newest["version"] == "1.1.0" and newest["api"] == 3 and newest["min_app"] == "2.1.0"
    assert newest["changes"] == "What v1.1.0 changed"
    assert {(f["python"], f["platform"]) for f in newest["files"]} == {("3.13", "win_amd64"), ("3.13", "linux_x86_64")}
    [offered] = first["files"]
    assert "python" not in offered and first["changes"] == "First"
    got = boss.get(f"/api/v1/{offered['url']}", headers=bearer)
    assert got.content == data and len(data) == offered["size"]
    assert hashlib.sha256(got.content).hexdigest() == offered["sha256"]
    assert got.headers["content-disposition"] == "attachment; filename*=UTF-8''one-1.0.0.zip"
    assert got.headers["cache-control"] == "private, no-store"

    [latest] = boss.get("/api/v1/tools", headers=bearer).json()
    urls = {f["name"]: f["url"] for f in latest["latest"]["files"]}
    assert set(urls) == {"notes.txt", "one 1.1 win.zip", "one-1.1-linux.zip"}
    assert boss.get(urls["notes.txt"], headers=bearer).content == b"hello"
    # members download with their login; the public media address never has them
    assert browser.get(f"/api/tools/files/{file['id']}").content == data
    assert boss.browser().get(f"/api/tools/files/{file['id']}").status_code == 401
    for path in (f"/media/{offered['sha256']}", f"/media/files/{offered['sha256']}"):
        assert boss.browser().get(path).status_code == 404

    # a token goes nowhere without its member
    for headers in ({}, {"Authorization": "Bearer pt_wrong"}):
        assert boss.browser(same_address=False).get(index, headers=headers).status_code == 401
    db.execute("DELETE FROM api_token")
    assert boss.browser(same_address=False).get(index, headers=bearer).status_code == 401
    assert boss.browser(same_address=False).get(f"/api/v1/{offered['url']}", headers=bearer).status_code == 401


def test_the_module_off_and_who_may_upload(boss, db, people):
    tool = new_tool(boss)
    member, bearer = token(boss, "ann")
    assert upload(member, tool, plugin()).status_code == 403
    assert upload(boss.browser(), tool, plugin()).status_code in (401, 403)
    set_setting(db, "tools.enabled", False)
    r = boss.get("/api/v1/plugins.json", headers=bearer)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "module_disabled"
    assert upload(boss, tool, plugin()).status_code == 404


@pytest.mark.parametrize("name, data, says", [
    ("one.zip", b"no zip", "not a ZIP"),
    ("one.zip", b"", "empty"),
    ("a/b.zip", b"x", "without folders"),
    ("..", b"x", "without folders"),
    ("", b"x", "without folders"),
    ("x" * 201, b"x", "at most 200"),
    ("one.zip", plugin(version="soon"), "a number such as"),
    ("one.zip", plugin(plugin_id="a b"), "may have letters"),
    ("one.zip", plugin(plugin_id=""), "must have an id"),
    ("one.zip", plugin(extra=["two/nfoforge-plugin.toml"]), "more than one plugin"),
    ("one.zip", plugin(extra=["one/a.pyd"]), "for which one system"),
])
def test_what_cannot_be_uploaded(boss, name, data, says):
    r = upload(boss, new_tool(boss), data, name)
    assert r.status_code == 422 and says in r.json()["detail"]["message"]
    assert not any(n.endswith(".tmp") for n in stored())


def test_a_large_upload_is_stopped(boss):
    r = upload(boss, new_tool(boss), b"x" * (5 * 1024 * 1024), "five.bin")
    assert r.status_code == 201  # more than any other request may send
    r = upload(boss, new_tool(boss, "Two"), b"x" * (128 * 1024 * 1024 + 1), "big.bin")
    assert r.status_code == 413
    assert not any(n.endswith(".tmp") for n in stored())


def test_a_release_takes_files_that_belong_together(boss, db):
    tool, other = new_tool(boss), new_tool(boss, "Other")

    def refused(answer, says, status=422):
        assert answer.status_code == status and says in answer.json()["detail"]["message"], answer.text

    refused(publish(boss, tool, "2.0", ("one.zip", plugin("1.0"))), "says it is version 1.0, not 2.0")
    refused(publish(boss, tool, "1.0", ("a.zip", plugin("1.0")), ("b.zip", plugin("1.0"))), "same plugin for the same system")
    refused(publish(boss, tool, "1.0", ("a.txt", b"1"), ("A.txt", b"2")), "Two files are named")
    assert db.execute("SELECT count(*) FROM tool_release").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM outbox_event").fetchone()[0] == 0
    theirs = upload(boss, other, b"x", "x.txt").json()["id"]
    refused(boss.post(f"/api/tools/{tool}/releases", json={"version": "1", "changelog": "x", "file_ids": [theirs]}),
            "is gone", 409)

    release = publish(boss, tool, "1.0", ("a.zip", plugin("1.0")), ("a.txt", b"1")).json()["id"]
    refused(publish(boss, other, "1.1", ("a.zip", plugin("1.1"))), "belongs to the tool One")
    # another app's plugin with the same id is another plugin
    assert publish(boss, other, "1.1", ("a.zip", plugin("1.1", app="videoforge"))).status_code == 201

    path = f"/api/tools/releases/{release}"
    refused(boss.patch(path, json={"version": "1.5"}), "says it is version 1.0")
    assert boss.patch(path, json={"changelog": "again"}).status_code == 200
    listed = {t["name"]: t["releases"][0]["files"] for t in boss.get("/api/tools").json()["tools"]}
    assert [f["name"] for f in listed["One"]] == ["a.txt", "a.zip"]
    keep = listed["One"][0]["id"]
    assert boss.patch(path, json={"version": "1.5", "file_ids": [keep]}).status_code == 200
    details = db.execute("SELECT details FROM activity_entry WHERE action = 'tool.release_edited' ORDER BY id DESC LIMIT 1")
    assert details.fetchone()[0]["changes"]["files"] == ["a.txt, a.zip", "a.txt"]


def test_unused_files_are_removed(boss, db):
    tool, other = new_tool(boss), new_tool(boss, "Other")
    first = publish(boss, tool, "1", ("same.bin", b"same bytes"), ("own.bin", b"own bytes")).json()["id"]
    publish(boss, other, "1", ("same.bin", b"same bytes"))
    same, own, loose = (hashlib.sha256(b).hexdigest() for b in (b"same bytes", b"own bytes", b"loose bytes"))
    assert {same, own} <= stored()
    waiting = upload(boss, tool, b"loose bytes", "loose.bin").json()["id"]
    assert boss.delete(f"/api/tools/releases/{first}").status_code == 204
    assert same in stored() and own not in stored() and loose in stored()
    assert boss.delete(f"/api/tools/files/{waiting}").status_code == 204
    assert boss.delete(f"/api/tools/files/{waiting}").status_code == 404
    assert loose not in stored()
    # an upload whose dialog was closed goes after a day
    upload(boss, tool, b"loose bytes", "loose.bin")
    db.execute("UPDATE tool_file SET created_at = now() - interval '2 days' WHERE release_id IS NULL")
    assert boss.delete(f"/api/tools/{other}").status_code == 204
    assert stored() == set()


# ---------------------------------------------------------------- GET /api/v1/releases/check


@pytest.fixture
def catalog(db, people):
    set_setting(db, "matching.group_tags", ["GRP"])
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title, original_title) VALUES"
               " ('movie', 10, 'The Movie', 'The Movie'), ('tv', 20, 'The Show', 'The Show')")
    db.execute("INSERT INTO catalog_season (series_id, season_number, name) VALUES (20, 1, 'Season 1')")


def test_checking_a_release_name(client, db, people, catalog):
    _, ann = token(client, "ann", "write")
    _, bob = token(client, "bob")

    def check(name, headers=ann, media_type="movie", tmdb_id=10):
        r = client.get("/api/v1/releases/check", headers=headers,
                       params={"name": name, "media_type": media_type, "tmdb_id": tmdb_id})
        assert r.status_code == 200, r.text
        return r.json()

    name = "The.Movie.2020.1080p.BluRay.x264-GRP"
    free = check(name)
    assert free["problem"] is None and free["claim"] is None and free["blocked"] is None
    assert (free["variant_key"], free["variant_label"], free["title"]) == ("res=1080p", "1080p", "The Movie")
    claim = client.post("/api/v1/claims", headers=ann,
                        json={"media_type": "movie", "tmdb_id": 10, "variant_key": free["variant_key"]})
    assert claim.status_code == 201, claim.text
    mine, theirs = check(name), check(name, bob)
    assert mine["claim"]["mine"] is True and mine["claim"]["id"] == claim.json()["id"]
    assert theirs["claim"]["mine"] is False and theirs["claim"]["member"] == "ann" and theirs["blocked"] == "taken"
    assert check(name.replace("1080p", "2160p"), bob)["claim"] is None

    season = check("The.Show.S01.1080p.WEB-DL-GRP", media_type="tv", tmdb_id=20)
    assert season["season_number"] == 1 and season["unlisted_message"] is None
    assert "Claim Season 7 anyway" in check("The.Show.S07.1080p.WEB-DL-GRP", media_type="tv", tmdb_id=20)["unlisted_message"]
    for text, problem in (("The.Movie.2020.1080p.BluRay.x264-OTHER", "not_our_group"),
                          ("The.Movie.2020.BluRay.x264-GRP", "missing_evidence")):
        found = check(text)
        assert found["problem"] == problem and found["problem_message"] and found["variant_key"] is None
    episode = check("The.Show.S01E02.1080p.WEB-DL-GRP", media_type="tv", tmdb_id=20)
    assert episode["problem"] == "episode"
    unknown = check(name, tmdb_id=99)
    assert unknown["blocked"] == "not_in_catalog"
    assert db.execute("SELECT count(*) FROM release").fetchone()[0] == 0

    assert client.get("/api/v1/releases/check", headers=ann).status_code == 422
    assert client.get("/api/v1/releases/check").status_code == 401
