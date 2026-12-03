"""Step 4.6: back up and restore with the commands in docs/install.md ("Backups").

The test takes the pg_dump, pg_restore and tar options from the documented
commands, so the procedure and this test cannot drift apart. It needs pg_dump
and pg_restore at least as new as the test server (skipped otherwise).
"""

from __future__ import annotations

import base64
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest

from enc0re.catalog.sync import PROJECTION_TABLES, refresh_catalog
from enc0re.config import get_config
from tests.conftest import ADMIN_URL, APP_DB, _clear_caches, db_url, login, make_user
from tests.test_catalog_sync import seed_source

INSTALL_DOC = Path(__file__).parents[2] / "docs" / "install.md"
RESTORED_DB = "enc0re_test_restored"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
WOFF2 = b"wOF2" + b"\x00" * 60


# ---------------------------------------------------------------- the documented commands


def _backup_section() -> str:
    text = INSTALL_DOC.read_text(encoding="utf-8")
    return text.split("\n## Backups\n", 1)[1].split("\n## ", 1)[0]


def documented(program: str) -> list[str]:
    """The `--` options of the documented `docker compose exec … <program>` line."""
    lines = [ln for ln in _backup_section().splitlines() if f" db {program} " in ln]
    assert len(lines) == 1, f"expected one {program} command in docs/install.md Backups"
    words = shlex.split(lines[0].split(f" db {program} ", 1)[1])
    return [w for w in words[: words.index(">" if ">" in words else "<")] if w.startswith("--")]


def _tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    # Windows installs from postgresql.org are not on PATH by default.
    candidates = sorted(
        Path("C:/Program Files/PostgreSQL").glob(f"*/bin/{name}.exe"),
        key=lambda p: int(p.parts[-3]) if p.parts[-3].isdigit() else 0,
    )
    return str(candidates[-1]) if candidates else None


def _major(tool: str) -> int:
    out = subprocess.run([tool, "--version"], capture_output=True, text=True, check=True).stdout
    return _parse_major(out)


def _parse_major(version_output: str) -> int:
    # "pg_dump (PostgreSQL) 19.0", or with a packager's suffix:
    # "pg_dump (PostgreSQL) 18.1 (Ubuntu 18.1-1.pgdg26.04+1)".
    match = re.search(r"\(PostgreSQL\)\s+(\d+)", version_output)
    if match is None:
        raise ValueError(f"unexpected --version output: {version_output!r}")
    return int(match.group(1))


@pytest.mark.parametrize(
    ("output", "major"),
    [
        ("pg_dump (PostgreSQL) 19.0\n", 19),
        ("pg_dump (PostgreSQL) 18.1 (Ubuntu 18.1-1.pgdg26.04+1)\n", 18),
        ("pg_restore (PostgreSQL) 16.11 (Debian 16.11-1.pgdg130+1)\n", 16),
    ],
)
def test_parse_major(output, major):
    assert _parse_major(output) == major


@pytest.fixture(scope="module")
def tools() -> dict[str, str]:
    found = {name: _tool(name) for name in ("pg_dump", "pg_restore", "tar")}
    missing = [name for name, path in found.items() if path is None]
    if missing:
        pytest.skip(f"not installed: {', '.join(missing)}")
    with psycopg.connect(ADMIN_URL) as conn:
        server = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
    if _major(found["pg_dump"]) < server:
        pytest.skip(f"pg_dump {_major(found['pg_dump'])} cannot dump a PostgreSQL {server} server")
    return found


def test_documented_commands_are_complete():
    dump = documented("pg_dump")
    assert "--format=custom" in dump and "--no-owner" in dump
    restore = documented("pg_restore")
    assert {"--single-transaction", "--exit-on-error", "--no-owner"} <= set(restore)
    # The documented pattern skips exactly the projection tables; catalog_sync_state
    # (one row the worker needs) stays in the backup.
    pattern = next(o for o in dump if o.startswith("--exclude-table-data="))
    regex = "^(" + pattern.split("=", 1)[1] + ")$"
    projection = {t.name for t in PROJECTION_TABLES}
    candidates = projection | {"catalog_sync_state", "claim", "catalog_title_new"}
    assert {t for t in candidates if re.match(regex, t)} == projection
    section = _backup_section()
    assert "tar -C /data/media -cf - ." in section and "tar -C /data/media -xf -" in section


# ---------------------------------------------------------------- round trip


def _snapshot(url: str) -> dict:
    """Every row of every table (as text) and every sequence position."""
    with psycopg.connect(url) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
            )
        ]
        rows = {
            t: [r[0] for r in conn.execute(f'SELECT "{t}"::text FROM "{t}" ORDER BY 1')]
            for t in tables
        }
        sequences = dict(
            conn.execute("SELECT sequencename, last_value FROM pg_sequences ORDER BY 1").fetchall()
        )
    return {"rows": rows, "sequences": sequences}


def _views(client) -> dict:
    """What the site serves, as a manager and as a member."""
    login(client, "boss")
    theming = client.get("/api/theming").json()
    branding = client.get("/api/branding").json()
    boss_avatar = client.get("/api/session").json()["user"]["avatar_url"]
    out = {
        "history": client.get("/api/claims/history").json(),
        "active": client.get("/api/claims/active").json(),
        "title_history": client.get("/api/titles/tv/1/history").json(),
        "branding": branding,
        "theming": theming,
        "settings": client.get("/api/group").json(),
        "files": {
            url: client.get(url).content
            for url in [
                branding["logo_url"],
                branding["favicon_url"],
                boss_avatar,
                *(a["url"] for a in theming["assets"]),
            ]
        },
    }
    client.cookies.clear()
    login(client, "ann")
    appearance = client.get("/api/account/appearance").json()
    out |= {
        "mine": client.get("/api/me/claims").json(),
        "appearance": appearance,
        "stylesheets": {
            url: client.get(url).text
            for url in (
                appearance["css_url"],
                branding["site_css_url"],
                *(t["css_url"] for t in branding["themes"]),
            )
            if url
        },
    }
    client.cookies.clear()
    return out


def _fill(client, db, source) -> None:
    seed_source(source)
    refresh_catalog()
    make_user(db, "boss", role="manager")
    make_user(db, "ann")
    login(client, "boss")
    patch = client.patch("/api/branding", json={"site_name": "Backup Group"})
    assert patch.status_code == 200, patch.text
    for kind, data in (("logo", PNG), ("favicon", GIF)):
        r = client.put(
            f"/api/branding/{kind}",
            content=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r.status_code == 200, r.text
    put = client.put(
        "/api/account/avatar", content=GIF, headers={"Content-Type": "application/octet-stream"}
    )
    assert put.status_code == 200, put.text
    asset = client.post("/api/theming/assets?label=Font", content=WOFF2).json()
    css = f"@font-face {{ font-family: F; src: url({asset['url']}) }}"
    assert client.patch("/api/theming", json={"site_css": css}).status_code == 200
    theme = client.post(
        "/api/theming/themes",
        json={
            "name": "Night",
            "palette": {"dark": {"accent": "#6a9a6a"}},
            "css": "a { color: red }",
        },
    )
    assert theme.status_code == 201, theme.text
    client.cookies.clear()

    login(client, "ann")
    r = client.patch(
        "/api/account/appearance",
        json={"theme_id": theme.json()["id"], "color_scheme": "dark", "custom_css": "b { x: 1 }"},
    )
    assert r.status_code == 200, r.text
    work = {"media_type": "tv", "tmdb_id": 1, "variant_key": "res=1080p"}
    kept = client.post("/api/claims", json={**work, "season_number": 1})
    assert kept.status_code == 201, kept.text
    dropped = client.post("/api/claims", json={**work, "season_number": 2})
    assert client.post(f"/api/claims/{dropped.json()['id']}/cancel", json={}).status_code == 200
    client.cookies.clear()


@pytest.fixture
def media(tmp_path, monkeypatch):
    monkeypatch.setattr(get_config(), "media_dir", str(tmp_path / "media"))
    return tmp_path / "media"


@pytest.fixture
def restored_db():
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {RESTORED_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {RESTORED_DB}")
    original = os.environ["ENC0RE_DATABASE_URL"]
    yield db_url(RESTORED_DB)
    from enc0re.db import get_engine

    get_engine().dispose()
    os.environ["ENC0RE_DATABASE_URL"] = original
    _clear_caches()
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {RESTORED_DB} WITH (FORCE)")


def test_backup_restores_into_an_empty_installation(
    tools, client, db, source, media, restored_db, tmp_path
):
    _fill(client, db, source)
    db.close()
    before = _views(client)
    before_db = _snapshot(db_url(APP_DB, "postgresql"))
    assert before_db["rows"]["catalog_title"]  # the catalog was copied

    # Back up: the documented options, this test's connection.
    dump = tmp_path / "database.dump"
    subprocess.run(
        [tools["pg_dump"], *documented("pg_dump"), f"--dbname={db_url(APP_DB, 'postgresql')}"],
        stdout=dump.open("wb"),
        check=True,
    )
    # The documented `tar -C DIR`, as a working directory (Windows paths confuse GNU tar).
    tar = subprocess.run(
        [tools["tar"], "-cf", "-", "."], cwd=media, capture_output=True, check=True
    ).stdout

    # Restore into an empty database and an empty media directory.
    with dump.open("rb") as stdin:
        subprocess.run(
            [
                tools["pg_restore"],
                *documented("pg_restore"),
                f"--dbname={db_url(RESTORED_DB, 'postgresql')}",
            ],
            stdin=stdin,
            check=True,
        )
    new_media = tmp_path / "new-media"
    new_media.mkdir()
    subprocess.run([tools["tar"], "-xf", "-"], cwd=new_media, input=tar, check=True)
    os.environ["ENC0RE_DATABASE_URL"] = restored_db
    _clear_caches()
    get_config().media_dir = str(new_media)
    from enc0re.migrate import upgrade

    upgrade()  # what the image does on start: a no-op on a backup of this version

    # Every row and sequence position is back, except the catalog copy.
    after_db = _snapshot(db_url(RESTORED_DB, "postgresql"))
    assert after_db["sequences"] == before_db["sequences"]
    projection = {t.name for t in PROJECTION_TABLES}
    for table, rows in before_db["rows"].items():
        expected = [] if table in projection else rows
        assert after_db["rows"][table] == expected, table
    assert sorted(p.name for p in new_media.iterdir()) == sorted(p.name for p in media.iterdir())

    # After the documented catalog copy, the site serves the same data.
    refresh_catalog()
    from fastapi.testclient import TestClient

    from enc0re.web.app import create_app

    with TestClient(create_app()) as restored:
        assert _views(restored) == before
