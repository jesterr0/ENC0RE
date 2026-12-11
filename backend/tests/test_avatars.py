"""Step 8.2: member avatars."""

import base64

import pytest

from enc0re.config import get_config
from tests.conftest import login, make_user

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
# Two frames (red and blue), each displayed for 250 ms, looping indefinitely.
GIF = base64.b64decode(
    "R0lGODlhBAACAIEAAP8AAAAAAAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQAGQAAACwAAAAA"
    "BAACAAAIBwABCBwoMCAAIfkEARkAAQAsAAAAAAQAAgCBAAD/AAAAAAAAAAAACAcAAQgcKDAgADs="
)
SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><rect width="1" height="1"/></svg>'
)


@pytest.fixture(autouse=True)
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(get_config(), "media_dir", str(tmp_path / "media"))
    return tmp_path / "media"


def put(client, data):
    return client.put(
        "/api/account/avatar", content=data, headers={"Content-Type": "application/octet-stream"}
    )


def test_upload_replace_remove(client, db, media):
    make_user(db, "pat")
    login(client, "pat")
    r = put(client, GIF)
    assert r.status_code == 200, r.text
    gif_url = r.json()["avatar_url"]
    assert gif_url.startswith("/media/avatar-") and gif_url.endswith(".gif")
    served = client.get(gif_url)
    assert served.headers["content-type"] == "image/gif" and served.content == GIF
    assert client.get("/api/session").json()["user"]["avatar_url"] == gif_url

    png_url = put(client, PNG).json()["avatar_url"]
    assert png_url.endswith(".png")
    assert client.get(gif_url).status_code == 404  # the old file is gone

    assert client.delete("/api/account/avatar").json() == {"avatar_url": None}
    assert client.get(png_url).status_code == 404
    assert client.get("/api/session").json()["user"]["avatar_url"] is None


def test_rejected_avatars(client, db):
    make_user(db, "pat")
    login(client, "pat")
    for data in (b"", b"hello", SVG):
        r = put(client, data)
        assert r.status_code == 422, data
    big = b"GIF89a" + b"\x00" * (2 * 1024 * 1024)
    assert put(client, big).status_code == 413
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    assert put(client, GIF).status_code in (401, 403)


def test_shared_file_survives_until_unused(client, db, media):
    make_user(db, "pat")
    make_user(db, "sam")
    login(client, "pat")
    url = put(client, GIF).json()["avatar_url"]
    client.cookies.clear()
    login(client, "sam")
    assert put(client, GIF).json()["avatar_url"] == url
    client.delete("/api/account/avatar")
    assert client.get(url).status_code == 200  # pat still uses it


def test_manager_removes_avatar(client, db):
    pat = make_user(db, "pat")
    make_user(db, "boss", role="manager")
    login(client, "pat")
    put(client, GIF)
    client.cookies.clear()
    login(client, "boss")
    listed = {m["username"]: m for m in client.get("/api/members").json()}
    assert listed["pat"]["avatar_url"].startswith("/media/avatar-")
    r = client.delete(f"/api/members/{pat.id}/avatar")
    assert r.status_code == 200 and r.json()["avatar_url"] is None
    assert client.delete("/api/members/999/avatar").status_code == 404


def test_members_cannot_remove_others(client, db):
    boss = make_user(db, "boss", role="manager")
    make_user(db, "pat")
    login(client, "pat")
    assert client.delete(f"/api/members/{boss.id}/avatar").status_code == 403


def test_avatar_map_for_members(client, db):
    make_user(db, "pat")
    make_user(db, "sam")
    login(client, "pat")
    url = put(client, GIF).json()["avatar_url"]
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    login(client, "sam")
    r = client.get("/api/avatars")
    assert r.status_code == 200
    assert r.json() == {"pat": url}  # sam has none, so is left out
    client.cookies.clear()
    assert client.get("/api/avatars").status_code == 401
