"""Back up and restore with the commands in docs/operating/backups.md
(from backend/tests/test_backup.py).

The test takes the pg_dump, pg_restore and tar options from the documented
commands, so the procedure and this test cannot drift apart. pg_dump and
pg_restore come from PATH, or from `docker exec` into the container named by
PARITY_PG_CONTAINER (such as the database's own); skipped when neither is
there or the tools are older than the server."""

from __future__ import annotations

import base64
import os
import re
import shlex
import shutil
import subprocess

import psycopg
import pytest

from conftest import ADMIN_URL, DB_NAME, ROOT, Browser, command, db_url, login, make_user, serve, server_env
from test_catalog_sync import PROJECTION, SOURCE_DB, refresh, seed, source  # noqa: F401  (fixture)

DOC = ROOT / "docs" / "operating" / "backups.md"
ORIGINAL_DB = f"{DB_NAME}_backup"
RESTORED_DB = f"{DB_NAME}_restored"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
WOFF2 = b"wOF2" + b"\x00" * 60
CONTAINER = os.environ.get("PARITY_PG_CONTAINER", "")


def documented(program: str) -> list[str]:
    """The `--` options of the documented `docker compose exec … <program>` line."""
    lines = [ln for ln in DOC.read_text("utf-8").splitlines() if f" db {program} " in ln]
    assert len(lines) == 1, f"expected one {program} command in docs/operating/backups.md"
    words = shlex.split(lines[0].split(f" db {program} ", 1)[1])
    return [w for w in words[: words.index(">" if ">" in words else "<")] if w.startswith("--")]


def parse_major(version_output: str) -> int:
    # "pg_dump (PostgreSQL) 19.0", or with a packager's suffix:
    # "pg_dump (PostgreSQL) 18.1 (Ubuntu 18.1-1.pgdg26.04+1)".
    match = re.search(r"\(PostgreSQL\)\s+(\d+)", version_output)
    if match is None:
        raise ValueError(f"unexpected --version output: {version_output!r}")
    return int(match.group(1))


@pytest.mark.parametrize(("output", "major"), [
    ("pg_dump (PostgreSQL) 19.0\n", 19),
    ("pg_dump (PostgreSQL) 18.1 (Ubuntu 18.1-1.pgdg26.04+1)\n", 18),
    ("pg_restore (PostgreSQL) 16.11 (Debian 16.11-1.pgdg130+1)\n", 16),
])
def test_parse_major(output, major):
    assert parse_major(output) == major


def test_documented_commands_are_complete():
    dump = documented("pg_dump")
    assert "--format=custom" in dump and "--no-owner" in dump
    restore = documented("pg_restore")
    assert {"--single-transaction", "--exit-on-error", "--no-owner"} <= set(restore)
    # The documented pattern skips exactly the projection tables; catalog_sync_state
    # (one row the worker needs) stays in the backup.
    pattern = next(o for o in dump if o.startswith("--exclude-table-data="))
    regex = "^(" + pattern.split("=", 1)[1] + ")$"
    candidates = set(PROJECTION) | {"catalog_sync_state", "claim", "catalog_title_new"}
    assert {t for t in candidates if re.match(regex, t)} == set(PROJECTION)
    text = DOC.read_text("utf-8")
    assert "tar -C /data/media -cf - ." in text and "tar -C /data/media -xf -" in text


@pytest.fixture(scope="module")
def pg_tool():
    """name -> argv prefix that runs it."""
    def prefix(name):
        if shutil.which(name):
            return [name]
        if CONTAINER and shutil.which("docker"):
            return ["docker", "exec", "-i", CONTAINER, name]
        return None

    tools = {name: prefix(name) for name in ("pg_dump", "pg_restore")}
    if None in tools.values() or not shutil.which("tar"):
        pytest.skip("pg_dump, pg_restore or tar not found (set PARITY_PG_CONTAINER to use a container's)")
    with psycopg.connect(ADMIN_URL) as conn:
        server = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
    version = subprocess.run([*tools["pg_dump"], "--version"], capture_output=True, text=True, check=True).stdout
    if parse_major(version) < server:
        pytest.skip(f"pg_dump {parse_major(version)} cannot dump a PostgreSQL {server} server")
    return tools


def table_rows(url: str) -> dict:
    """Every row of every table (as text) and every sequence position."""
    with psycopg.connect(url) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
        rows = {t: [r[0] for r in conn.execute(f'SELECT "{t}"::text FROM "{t}" ORDER BY 1')] for t in tables}
        sequences = dict(conn.execute("SELECT sequencename, last_value FROM pg_sequences ORDER BY 1").fetchall())
    return {"rows": rows, "sequences": sequences}


def views(url: str) -> dict:
    """What the site serves, as a manager and as a member."""
    with Browser(url) as c:
        login(c, "boss")
        theming = c.get("/api/theming").json()
        branding = c.get("/api/branding").json()
        out = {
            "history": c.get("/api/claims/history").json(),
            "active": c.get("/api/claims/active").json(),
            "title_history": c.get("/api/titles/tv/1/history").json(),
            "branding": branding,
            "theming": theming,
            "settings": c.get("/api/group").json(),
            "files": {u: c.get(u).content for u in [
                branding["logo_url"], branding["favicon_url"],
                c.get("/api/session").json()["user"]["avatar_url"],
                *(a["url"] for a in theming["assets"]),
            ]},
        }
    with Browser(url) as c:
        login(c, "ann")
        appearance = c.get("/api/account/appearance").json()
        out |= {
            "mine": c.get("/api/me/claims").json(),
            "appearance": appearance,
            "stylesheets": {u: c.get(u).text for u in (
                appearance["css_url"], branding["site_css_url"], *(t["css_url"] for t in branding["themes"]),
            ) if u},
        }
    return out


def fill(url: str, db) -> None:
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    octet = {"Content-Type": "application/octet-stream"}
    with Browser(url) as c:
        login(c, "boss")
        assert c.patch("/api/branding", json={"site_name": "Backup Group"}).status_code == 200
        for kind, data in (("logo", PNG), ("favicon", GIF)):
            r = c.put(f"/api/branding/{kind}", content=data, headers=octet)
            assert r.status_code == 200, r.text
        assert c.put("/api/account/avatar", content=GIF, headers=octet).status_code == 200
        asset = c.post("/api/theming/assets?label=Font", content=WOFF2).json()
        css = f"@font-face {{ font-family: F; src: url({asset['url']}) }}"
        assert c.patch("/api/theming", json={"site_css": css}).status_code == 200
        theme = c.post("/api/theming/themes", json={
            "name": "Night", "palette": {"dark": {"accent": "#6a9a6a"}}, "css": "a { color: red }"})
        assert theme.status_code == 201, theme.text
    with Browser(url) as c:
        login(c, "ann")
        r = c.patch("/api/account/appearance", json={
            "theme_id": theme.json()["id"], "color_scheme": "dark", "custom_css": "b { x: 1 }"})
        assert r.status_code == 200, r.text
        work = {"media_type": "tv", "tmdb_id": 1, "variant_key": "res=1080p"}
        assert c.post("/api/claims", json={**work, "season_number": 1}).status_code == 201
        dropped = c.post("/api/claims", json={**work, "season_number": 2})
        assert c.post(f"/api/claims/{dropped.json()['id']}/cancel", json={}).status_code == 200


def fresh_database(name: str) -> str:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    return db_url(name)


def drop_database(name: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def original(tmp_path):
    """An installation of its own (database, media, server), so the ids it
    uses don't shift the snapshots of the tests on the session server."""
    url = fresh_database(ORIGINAL_DB)
    media = tmp_path / "media"
    env = {**server_env(0), "ENC0RE_DATABASE_URL": url, "ENC0RE_MEDIA_DIR": str(media)}
    subprocess.run(command("migrate"), env=env, cwd=ROOT / "parity", check=True, capture_output=True)
    yield url, media, env
    drop_database(ORIGINAL_DB)


@pytest.fixture
def restored():
    yield fresh_database(RESTORED_DB)
    drop_database(RESTORED_DB)


def test_backup_restores_into_an_empty_installation(pg_tool, source, original, restored, tmp_path):
    original_url, media, original_env = original
    seed(source)
    catalog = {"ENC0RE_CATALOG_DATABASE_URL": db_url(SOURCE_DB)}
    done = subprocess.run(command("catalog-refresh"), cwd=ROOT / "parity", capture_output=True, text=True,
                          env={**original_env, **catalog})
    assert done.returncode == 0, done.stderr
    with psycopg.connect(original_url, autocommit=True) as db, \
            serve("backup", ENC0RE_DATABASE_URL=original_url, ENC0RE_MEDIA_DIR=str(media)) as url:
        fill(url, db)
        before = views(url)
    before_db = table_rows(original_url)
    assert before_db["rows"]["catalog_title"]  # the catalog was copied

    # Back up: the documented options, this test's connection.
    dump = tmp_path / "database.dump"
    with dump.open("wb") as out:
        subprocess.run([*pg_tool["pg_dump"], *documented("pg_dump"), f"--dbname={original_url}"],
                       stdout=out, check=True)
    # The documented `tar -C DIR`, as a working directory.
    tar = subprocess.run(["tar", "-cf", "-", "."], cwd=media, capture_output=True, check=True).stdout

    # Restore into an empty database and an empty media folder.
    with dump.open("rb") as stdin:
        subprocess.run([*pg_tool["pg_restore"], *documented("pg_restore"), f"--dbname={restored}"],
                       stdin=stdin, check=True)
    new_media = tmp_path / "new-media"
    new_media.mkdir()
    subprocess.run(["tar", "-xf", "-"], cwd=new_media, input=tar, check=True)
    env = {**server_env(0), "ENC0RE_DATABASE_URL": restored, "ENC0RE_MEDIA_DIR": str(new_media)}
    # What the image does on start: a no-op on a backup of this version.
    subprocess.run(command("migrate"), env=env, cwd=ROOT / "parity", check=True, capture_output=True)

    # Every row and sequence position is back, except the catalog copy.
    after_db = table_rows(restored)
    assert after_db["sequences"] == before_db["sequences"]
    for table, rows in before_db["rows"].items():
        assert after_db["rows"][table] == ([] if table in PROJECTION else rows), table
    assert sorted(p.name for p in new_media.iterdir()) == sorted(p.name for p in media.iterdir())

    # After the documented catalog copy, the site serves the same data.
    done = subprocess.run(command("catalog-refresh"), cwd=ROOT / "parity", capture_output=True, text=True,
                          env={**env, **catalog})
    assert done.returncode == 0, done.stderr
    with serve("restored", ENC0RE_DATABASE_URL=restored, ENC0RE_MEDIA_DIR=str(new_media)) as url:
        assert views(url) == before
