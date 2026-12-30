"""Upgrade check: move an install from the last Python core to the Rust core.

core/PORTING.md, "Moving an install": upgrade with the last Python release
(its database is then at Alembic 0042), then run `enc0re adopt-database` from
the Rust core. Settings, branding and history must survive, and the group's
release source and a completion consumer must then complete a claim through
the new core.

1. Build the old core's wheel from a git ref and install it, with its locked
   dependencies, into a virtual environment outside the checkout.
2. The old core migrates an empty database, copies a small catalog, and
   through its HTTP API gets a manager, settings, a source, a logo, a theme,
   site CSS, a canceled claim (history) and an active season claim.
3. The Rust core (this checkout's binary) adopts the database and starts
   `web` on the same database and media folder, then serves the same
   settings, branding, themes and history.
4. A completion consumer is added; the reference adapter's source feeds an
   episode and a season pack; the Rust worker completes the claim once and the
   reference consumer writes one event. Replaying the feed and running the
   worker and the consumer again changes nothing.

Run from the repository root (it needs psycopg, `uv` and `git`), after
`cargo build` in core/:

    uv run --project parity python scripts/upgrade_check.py --from <git ref>

The admin URL (a PostgreSQL superuser, libpq form) comes from
ENC0RE_TEST_ADMIN_URL. Two databases are created and dropped:
enc0re_upgrade and enc0re_upgrade_catalog.
"""

from __future__ import annotations

import argparse
import base64
import http.cookiejar
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg

ROOT = Path(__file__).resolve().parents[1]
APP_DB = "enc0re_upgrade"
CATALOG_DB = "enc0re_upgrade_catalog"
PASSWORD = "upgrade-check-password"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
SHOW = 1399
PACK = "Show.S01.2160p.WEB-DL.DV-GRP"


def step(msg: str) -> None:
    print(f"--- {msg}", flush=True)


def check(condition: bool, msg: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {msg}")


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("$", " ".join(str(c) for c in cmd), flush=True)
    try:
        return subprocess.run(cmd, check=True, **kw)
    except subprocess.CalledProcessError as err:
        for stream in (err.stdout, err.stderr):
            if stream:
                print(
                    stream if isinstance(stream, str) else stream.decode(errors="replace"),
                    file=sys.stderr,
                )
        raise


# ---------------------------------------------------------------- building


def extract(ref: str, dest: Path) -> Path:
    """`git archive <ref>` of the Python core into dest."""
    data = subprocess.run(
        ["git", "archive", "--format=tar", ref, "backend"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    return dest


def build_wheel(project: Path, out: Path) -> Path:
    before = set(out.glob("*.whl"))
    run(["uv", "build", "--wheel", "--out-dir", str(out), str(project)])
    (wheel,) = set(out.glob("*.whl")) - before
    return wheel


def venv(path: Path, backend: Path, wheels: list[Path]) -> Path:
    """A venv with the core's locked dependencies and the given wheels."""
    run(["uv", "venv", "--python", "3.13", str(path)])
    python = path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    reqs = path / "requirements.txt"
    run(
        ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes"]
        + ["--output-file", str(reqs)],
        cwd=backend,
        stdout=subprocess.DEVNULL,
    )
    # psycopg's own libpq build, so the machine needs no libpq of its own.
    run(
        ["uv", "pip", "install", "--python", str(python), "-r", str(reqs), "psycopg[binary]"]
        + [str(w) for w in wheels]
    )
    return python.parent


# ---------------------------------------------------------------- databases


def libpq(admin: str, database: str) -> str:
    parts = urlsplit(admin)
    return urlunsplit(parts._replace(path=f"/{database}"))


def recreate(admin: str, *names: str) -> None:
    with psycopg.connect(admin, autocommit=True) as conn:
        for name in names:
            conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            conn.execute(f"CREATE DATABASE {name}")


def drop(admin: str, *names: str) -> None:
    with psycopg.connect(admin, autocommit=True) as conn:
        for name in names:
            conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def seed_catalog(url: str) -> None:
    schema = (ROOT / "parity" / "fixtures" / "tmdb_service_schema.sql").read_text()
    with psycopg.connect(url) as conn:
        conn.execute(schema)
        conn.execute("INSERT INTO series_genres VALUES (18, 'Drama')")
        conn.execute(
            "INSERT INTO series (id, name, original_name, first_air_date, popularity, imdb_id)"
            " VALUES (%s, 'Show', 'Show', '2011-04-17', 50, 'tt0944947')",
            (SHOW,),
        )
        conn.execute("INSERT INTO series_genres_assoc VALUES (%s, 18)", (SHOW,))
        for n in (1, 2):
            conn.execute(
                "INSERT INTO series_seasons (id, series_id, season_number, name, episode_count)"
                " VALUES (%s, %s, %s, %s, 10)",
                (n, SHOW, n, f"Season {n}"),
            )
        conn.execute(
            "INSERT INTO movie (id, title, original_title, release_date, popularity, vote_count)"
            " VALUES (603, 'Movie', 'Movie', '1999-03-31 00:00', 40, 100)"
        )


# ---------------------------------------------------------------- the core


class Core:
    """One installed core version, run as its own processes."""

    def __init__(self, enc0re: Path, env: dict[str, str], cwd: Path):
        self.enc0re, self.env, self.cwd = enc0re, env, cwd
        self.web: subprocess.Popen | None = None
        self.url = ""

    def exe(self, name: str) -> str:
        assert name == "enc0re"
        return str(self.enc0re)

    def cli(self, *args: str, **env: str) -> str:
        out = run(
            [self.exe("enc0re"), *args],
            env={**self.env, **env},
            cwd=self.cwd,
            capture_output=True,
            text=True,
        ).stdout
        print(out, end="", flush=True)
        return out

    def start_web(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.web = subprocess.Popen(
            [self.exe("enc0re"), "web", "--host", "127.0.0.1", "--port", str(port)],
            env=self.env,
            cwd=self.cwd,
        )
        deadline = time.monotonic() + 30
        while True:
            try:
                urllib.request.urlopen(f"{self.url}/api/version", timeout=2)
                return
            except (urllib.error.URLError, ConnectionError):
                check(self.web.poll() is None, "the web server exited")
                check(time.monotonic() < deadline, "the web server did not start")
                time.sleep(0.2)

    def stop_web(self) -> None:
        if self.web:
            self.web.terminate()
            self.web.wait(timeout=30)
            self.web = None

    def worker_until(self, done, seconds: float = 60) -> None:
        """Run `enc0re worker` until done() is true, then a few more rounds."""
        proc = subprocess.Popen(
            [self.exe("enc0re"), "worker"],
            env={**self.env, "ENC0RE_WORKER_POLL_SECONDS": "0.5"},
            cwd=self.cwd,
        )
        try:
            deadline = time.monotonic() + seconds
            while not done():
                check(proc.poll() is None, "the worker exited")
                check(time.monotonic() < deadline, "the worker did not finish in time")
                time.sleep(0.5)
            time.sleep(3)  # more rounds: nothing may happen twice
        finally:
            proc.terminate()
            proc.wait(timeout=30)


class Api:
    """A logged-in member of the site, over plain HTTP."""

    def __init__(self, base: str):
        self.base = base
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.csrf = "anonymous"

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, expect=200):
        data, headers = None, {"X-CSRF-Token": self.csrf}
        if raw is not None:
            data, headers["Content-Type"] = raw, "application/octet-stream"
        elif body is not None:
            data, headers["Content-Type"] = (
                json.dumps(body).encode(),
                "application/json",
            )
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req) as resp:
                status, content, ctype = (
                    resp.status,
                    resp.read(),
                    resp.headers["Content-Type"],
                )
        except urllib.error.HTTPError as err:
            status, content, ctype = err.code, err.read(), err.headers["Content-Type"]
        check(status == expect, f"{method} {path}: {status} {content[:300]!r}")
        if ctype and ctype.startswith("application/json"):
            return json.loads(content)
        return content

    def login(self, username: str) -> None:
        me = self.call("POST", "/api/auth/login", {"username": username, "password": PASSWORD})
        self.csrf = me["csrf_token"]

    def get(self, path: str):
        return self.call("GET", path)


def prepare(api: Api) -> dict:
    """What a group sets up before the upgrade. Returns the claim and source token."""
    api.call("PATCH", "/api/group", {"name": "Upgrade Group", "group_tags": ["GRP"]})
    source = api.call(
        "POST",
        "/api/sources",
        {"name": "tracker", "label": "Tracker", "trusted": True, "mode": "trusted"},
        expect=201,
    )
    api.call("PUT", "/api/branding/logo", raw=PNG)
    theme = api.call(
        "POST",
        "/api/theming/themes",
        {
            "name": "Night",
            "palette": {"dark": {"accent": "#6a9a6a"}},
            "css": "a { color: red }",
        },
        expect=201,
    )
    api.call("PATCH", "/api/theming", {"site_css": "body { letter-spacing: 0.01em }"})
    api.call(
        "PATCH",
        "/api/account/appearance",
        {"theme_id": theme["id"], "color_scheme": "dark"},
    )
    work = {"media_type": "tv", "tmdb_id": SHOW}
    dropped = api.call(
        "POST",
        "/api/claims",
        {**work, "season_number": 2, "variant_key": "res=1080p"},
        expect=201,
    )
    api.call("POST", f"/api/claims/{dropped['id']}/cancel", {})
    claim = api.call(
        "POST",
        "/api/claims",
        {**work, "season_number": 1, "variant_key": "res=2160p"},
        expect=201,
    )
    return {"claim": claim["id"], "dropped": dropped["id"], "token": source["token"]}


def views(api: Api, dropped: int) -> dict:
    """What must survive the upgrade unchanged."""
    branding = api.get("/api/branding")
    # The presets are what the core offers, not the group's own: a newer core may
    # add to them. The group's profile is still compared.
    group = api.get("/api/group")
    for presets in ("attribute_presets", "qualifier_presets"):
        del group["profile"][presets]
    return {
        "group": group,
        "branding": branding,
        "logo": api.get(branding["logo_url"]),
        "theming": api.get("/api/theming"),
        "appearance": api.get("/api/account/appearance"),
        "stylesheets": [api.get(t["css_url"]) for t in branding["themes"] if t["css_url"]],
        "dropped": api.get(f"/api/claims/{dropped}"),
        "sources": [{k: s[k] for k in ("id", "name", "trusted")} for s in api.get("/api/sources")],
    }


def kept(before, after) -> bool:
    """`after` still has everything `before` had, unchanged. A newer core may add
    fields (a minor version only adds), so extra keys in `after` are fine."""
    if isinstance(before, dict):
        return isinstance(after, dict) and all(
            k in after and kept(v, after[k]) for k, v in before.items()
        )
    if isinstance(before, list):
        return (
            isinstance(after, list)
            and len(after) == len(before)
            and all(kept(b, a) for b, a in zip(before, after, strict=True))
        )
    return before == after


def lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def feed(path: Path, published: datetime) -> None:
    stamp = published.isoformat()
    item = {"uploaded_at": stamp, "tmdb": {"type": "tv", "id": SHOW}}
    path.write_text(
        json.dumps(
            {
                "torrents": [
                    {"id": 1, "name": "Show.S01E01.2160p.WEB-DL.DV-GRP", **item},
                    {"id": 2, "name": PACK, "season_pack": True, "season": 1, **item},
                ]
            }
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------- the check


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--from",
        dest="old_ref",
        required=True,
        help="git ref of the last Python core release (its database at Alembic 0042)",
    )
    parser.add_argument(
        "--core",
        type=Path,
        default=ROOT / "core" / "target" / "debug" / "enc0re",
        help="the Rust core's binary (default: the debug build)",
    )
    parser.add_argument("--keep", action="store_true", help="keep the work folder and databases")
    args = parser.parse_args()
    check(args.core.exists(), f"build the Rust core first: {args.core} is missing")
    admin = os.environ.get(
        "ENC0RE_TEST_ADMIN_URL",
        "postgresql://postgres:postgres@localhost:5432/postgres",
    )
    work = Path(tempfile.mkdtemp(prefix="enc0re-upgrade-"))
    print(f"work folder: {work}")
    try:
        return check_upgrade(args.old_ref, args.core.resolve(), admin, work)
    finally:
        if not args.keep:
            drop(admin, APP_DB, CATALOG_DB)
            shutil.rmtree(work, ignore_errors=True)


def reference(*args: str, env: dict[str, str], cwd: Path) -> None:
    """Run the reference adapter from this checkout (standard library only)."""
    module = "enc0re_reference_adapter." + args[0]
    src = str(ROOT / "adapters" / "reference" / "src")
    run([sys.executable, "-m", module, *args[1:]], env={**env, "PYTHONPATH": src}, cwd=cwd)


def check_upgrade(old_ref: str, rust: Path, admin: str, work: Path) -> int:
    step(f"build: the Python core from {old_ref}")
    old_src = extract(old_ref, work / "old-src")
    old_wheel = build_wheel(old_src / "backend", work / "wheels")
    old_bin = venv(work / "venv-old", old_src / "backend", [old_wheel])

    step("databases and media")
    recreate(admin, APP_DB, CATALOG_DB)
    seed_catalog(libpq(admin, CATALOG_DB))
    run_dir = work / "run"  # no .env here, so only this environment applies
    (run_dir / "media").mkdir(parents=True)
    events_file = run_dir / "completions.jsonl"
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("ENC0RE_")},
        # The SQLAlchemy form, as an install's .env has it; the Rust core accepts it too.
        "ENC0RE_DATABASE_URL": libpq(admin, APP_DB).replace(
            "postgresql://", "postgresql+psycopg://", 1
        ),
        "ENC0RE_CATALOG_DATABASE_URL": libpq(admin, CATALOG_DB),
        "ENC0RE_MEDIA_DIR": str(run_dir / "media"),
        "ENC0RE_FRONTEND_DIR": "",
        "ENC0RE_SECURE_COOKIES": "false",
        "ENC0RE_LOG_LEVEL": "WARNING",
    }
    python = old_bin / ("enc0re.exe" if os.name == "nt" else "enc0re")
    old, new = Core(python, env, run_dir), Core(rust, env, run_dir)

    step("Python core: install, set up the group, claim a season")
    old_version = old.cli("--version").split()[-1]
    old.cli("migrate")
    old.cli("catalog-refresh")
    old.cli("create-manager", "boss", ENC0RE_NEW_PASSWORD=PASSWORD)
    old.start_web()
    try:
        api = Api(old.url)
        api.login("boss")
        made = prepare(api)
        before = views(api, made["dropped"])
        check(api.get(f"/api/claims/{made['claim']}")["state"] == "active", "claim is active")
    finally:
        old.stop_web()

    step("Rust core: `migrate` refuses the database, `adopt-database` takes it over")
    new_version = new.cli("--version").split()[-1]
    print(f"moving {old_version} -> {new_version}")
    refused = subprocess.run(
        [str(rust), "migrate"], env=env, cwd=run_dir, capture_output=True, text=True
    )
    check(
        refused.returncode != 0 and "adopt-database" in refused.stdout + refused.stderr,
        "`migrate` points a Python database at adopt-database",
    )
    new.cli("adopt-database")
    new.start_web()
    try:
        new.cli("promote-admin", "boss")
        api = Api(new.url)
        api.login("boss")
        check(api.get("/api/session")["user"]["role"] == "admin", "operator can select an Admin")
        check(api.get("/api/version")["version"] == new_version, "the new core is serving")
        after = views(api, made["dropped"])
        for key in before:
            check(kept(before[key], after[key]), f"{key} changed during the move")

        step(
            "a consumer is added; the source feeds an episode and a season pack; the worker completes the claim"
        )
        consumer = api.call(
            "POST",
            "/api/consumers",
            {"name": "reference", "label": "Reference", "events": ["claim.completed"]},
            expect=201,
        )
        time.sleep(1)  # published after the claim was made
        feed_path = run_dir / "feed.json"
        feed(feed_path, datetime.now(UTC))
        source_env = {**env, "ENC0RE_URL": new.url, "ENC0RE_SOURCE_TOKEN": made["token"]}
        consumer_env = {
            **env,
            "ENC0RE_URL": new.url,
            "ENC0RE_CONSUMER_TOKEN": consumer["token"],
            "ENC0RE_REFERENCE_EVENTS_FILE": str(events_file),
        }
        reference("source", str(feed_path), env=source_env, cwd=run_dir)

        def completed() -> bool:
            if api.get(f"/api/claims/{made['claim']}")["state"] != "completed":
                return False
            reference("consumer", "--once", env=consumer_env, cwd=run_dir)
            return bool(lines(events_file))

        new.worker_until(completed)

        step("replay the feed, run the worker and the consumer again: nothing changes")
        claim = api.get(f"/api/claims/{made['claim']}")
        reference("source", str(feed_path), "--replay", env=source_env, cwd=run_dir)
        new.worker_until(lambda: True)
        reference("consumer", "--once", env=consumer_env, cwd=run_dir)
        check(api.get(f"/api/claims/{made['claim']}") == claim, "replay changed the claim")

        events = lines(events_file)
        check(len(events) == 1, f"one completion event, got {len(events)}")
        check(events[0]["claim"]["id"] == made["claim"], "the event is for the claim")
        check(events[0]["release"]["name"] == PACK, "the event names the season pack")
        kinds = [e["kind"] for e in claim["events"]]
        check(kinds.count("completed") == 1, f"completed once, events: {kinds}")
        check(claim["completion"] is not None, "the claim links its release")
        for key in before:
            check(
                kept(before[key], views(api, made["dropped"])[key]),
                f"{key} changed after completion",
            )
    finally:
        new.stop_web()

    print(
        f"OK: moved {old_version} -> {new_version}; the claim completed once through the adapters"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
