"""Black-box parity tests: the same HTTP checks against either core.

    PARITY_SERVER=python uv run pytest     # the Python core (backend/)
    PARITY_SERVER=rust uv run pytest       # the Rust core (core/, built first)

Each run starts the chosen core on a fresh database and talks to it only over
HTTP. Setup the API can't do (a member with a known password, an expired
challenge) is done with SQL, which both cores share. Tables are emptied
before every test.

ENC0RE_TEST_ADMIN_URL is a superuser libpq URL (default: local postgres/postgres).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER = os.environ.get("PARITY_SERVER", "rust")
ADMIN_URL = os.environ.get(
    "ENC0RE_TEST_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/postgres"
)
DB_NAME = f"enc0re_parity_{SERVER}"
# Uploaded avatars and branding images; emptied when the server starts.
MEDIA_DIR = ROOT / "parity" / f".media-{SERVER}"
SETUP_TOKEN = "parity-setup-token"

PASSWORD = "correct horse battery"
# argon2-cffi PasswordHasher().hash(PASSWORD): both cores verify it.
PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$MhmSNSI2PYRBaKaA1fcOjg$"
    "Qja2YNwW7r8AdvWyqW7i70dc8lbBUOUs8qcJKtYC8r8"
)
ANON = {"X-CSRF-Token": "anonymous"}
DEFAULT_PROFILE = (
    '{"variants": [{"res": "1080p"}, {"res": "2160p"}], "attributes": [{"key": "res", '
    '"label": "Resolution", "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", '
    '"label": "2160p"}], "default": null}]}'
)
# Tables that hold migration bookkeeping or seed rows, kept between tests.
KEEP = {"_sqlx_migrations", "alembic_version", "catalog_sync_state", "variant_profile"}


def db_url(name: str) -> str:
    base, _, _ = ADMIN_URL.rpartition("/")
    return f"{base}/{name}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_env(port: int) -> dict[str, str]:
    return {
        **os.environ,
        "ENC0RE_DATABASE_URL": db_url(DB_NAME),
        # Only checked for being set: the web server never connects to it.
        "ENC0RE_CATALOG_DATABASE_URL": "postgresql://catalog.invalid/tmdb",
        "ENC0RE_SETUP_TOKEN": SETUP_TOKEN,
        "ENC0RE_SECURE_COOKIES": "false",
        "ENC0RE_FRONTEND_DIR": "",
        "ENC0RE_DOCS_PATH": "",
        "ENC0RE_LOG_LEVEL": "WARNING",
        "ENC0RE_FORWARDED_ALLOW_IPS": "127.0.0.1",
        "ENC0RE_MEDIA_DIR": str(MEDIA_DIR),
    }


def command(*args: str) -> list[str]:
    if SERVER == "python":
        return ["uv", "run", "--project", str(ROOT / "backend"), "enc0re", *args]
    if SERVER == "rust":
        binary = ROOT / "core" / "target" / "debug" / "enc0re"
        if not binary.exists():
            pytest.exit(f"build the Rust core first: {binary} is missing", returncode=2)
        return [str(binary), *args]
    pytest.exit(f"PARITY_SERVER must be python or rust, not {SERVER!r}", returncode=2)


@contextlib.contextmanager
def serve(log_name: str = SERVER, **overrides: str) -> Iterator[str]:
    """Run `web` on the parity database with `server_env` plus `overrides`;
    yields its base URL. The session server is one; tests that need other
    configuration (the user guide) start their own next to it."""
    port = free_port()
    env = {**server_env(port), **overrides}
    log = open(ROOT / "parity" / f".server-{log_name}.log", "w")
    # The cwd has no .env, so only the variables above apply.
    proc = subprocess.Popen(
        command("web", "--host", "127.0.0.1", "--port", str(port), "--no-migrate"),
        env=env, cwd=ROOT / "parity", stdout=log, stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    try:
        while True:
            try:
                if httpx.get(f"{url}/api/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"the {SERVER} server did not start; see parity/.server-{log_name}.log")
            time.sleep(0.2)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {DB_NAME}")
    shutil.rmtree(MEDIA_DIR, ignore_errors=True)
    subprocess.run(command("migrate"), env=server_env(0), cwd=ROOT / "parity", check=True,
                   capture_output=True)
    with serve() as url:
        yield url


@pytest.fixture(scope="session")
def _tables(base_url) -> str:
    with psycopg.connect(db_url(DB_NAME)) as conn:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
            )
        ]
    return ", ".join(n for n in names if n not in KEEP)


@pytest.fixture(autouse=True)
def _clean(_tables) -> None:
    with psycopg.connect(db_url(DB_NAME)) as conn:
        conn.execute(f"TRUNCATE {_tables} CASCADE")
        conn.execute("TRUNCATE variant_profile")
        conn.execute(
            "INSERT INTO variant_profile (version, definition) VALUES (1, %s::jsonb)",
            (DEFAULT_PROFILE,),
        )
        conn.execute(
            "UPDATE catalog_sync_state SET requested_at = NULL, last_started_at = NULL,"
            " last_success_at = NULL, last_error_at = NULL, last_error = NULL,"
            " title_count = NULL, season_count = NULL, duration_seconds = NULL"
        )


@pytest.fixture
def db(_clean) -> Iterator[psycopg.Connection]:
    """A connection to the server's database, autocommit."""
    with psycopg.connect(db_url(DB_NAME), autocommit=True) as conn:
        yield conn


# Each client gets its own address (through the trusted-proxy header), so the
# servers' in-memory login limits don't carry over between tests.
_addresses = itertools.count(1)


def new_address() -> str:
    n = next(_addresses)
    return f"198.18.{n // 250}.{n % 250 + 1}"


class Browser(httpx.Client):
    """One browser: its own cookies, CSRF header and client address."""

    def __init__(self, base_url: str, address: str | None = None) -> None:
        super().__init__(
            base_url=base_url,
            headers={"X-Forwarded-For": address or new_address()},
            timeout=30,
        )

    def browser(self, same_address: bool = True) -> Browser:
        """Another browser on the same server, by default from the same address."""
        return Browser(str(self.base_url), self.headers["X-Forwarded-For"] if same_address else None)


@pytest.fixture
def client(base_url) -> Iterator[Browser]:
    with Browser(base_url) as c:
        yield c


def make_user(
    db: psycopg.Connection, username: str, role: str = "member", *, active: bool = True
) -> int:
    return db.execute(
        "INSERT INTO app_user (username, password_hash, role, is_active)"
        " VALUES (%s, %s, %s, %s) RETURNING id",
        (username, PASSWORD_HASH, role, active),
    ).fetchone()[0]


def eventually(check, seconds: float = 2.0) -> bool:
    """For database checks right after a request: the Python core commits a
    request's transaction after it has sent the response."""
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def login(client: httpx.Client, username: str, password: str = PASSWORD) -> dict:
    """Log in and make the client send the session's CSRF token from now on."""
    r = client.post(
        "/api/auth/login", json={"username": username, "password": password}, headers=ANON
    )
    assert r.status_code == 200, r.text
    body = r.json()
    client.headers["X-CSRF-Token"] = body["csrf_token"]
    return body


SNAPSHOTS = Path(__file__).resolve().parent.parent / "snapshots"


PYDANTIC_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?Z$")
ISO_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?\+00:00$")
# Times under names that don't end in _at.
TIME_KEYS = {"at", "owner_since"}


def _normalize(value):
    """Ids and timestamps differ between runs; keep only whether they are set."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if v is not None and (k == "id" or k.endswith("_id") and k != "tmdb_id"):
                out[k] = f"<{k}>"
            elif isinstance(v, str) and (k.endswith("_at") or k in TIME_KEYS) and PYDANTIC_TIME.match(v):
                # A time in another format stays as it is, so the comparison fails.
                out[k] = f"<{k}>"
            elif isinstance(v, str) and (k.endswith("_at") or k in TIME_KEYS) and ISO_TIME.match(v):
                # Python's isoformat(), as event payloads carry it.
                out[k] = f"<{k} iso>"
            else:
                out[k] = _normalize(v)
        return out
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    return value


def _type_mismatch(got, want, path="$"):
    """The first place a number or boolean differs in type (`10` vs `10.0`,
    `1` vs `true`), which `==` lets through; None when there is none."""
    if isinstance(got, (bool, int, float)) and isinstance(want, (bool, int, float)):
        return None if type(got) is type(want) else f"{path}: {got!r} vs {want!r}"
    if isinstance(got, dict) and isinstance(want, dict):
        for key in got.keys() & want.keys():
            if found := _type_mismatch(got[key], want[key], f"{path}.{key}"):
                return found
    if isinstance(got, list) and isinstance(want, list):
        for i, (g, w) in enumerate(zip(got, want)):
            if found := _type_mismatch(g, w, f"{path}[{i}]"):
                return found
    return None


@pytest.fixture
def snapshot(request):
    """Record a response on the Python core; compare the Rust core's to it.

    `snapshot(label, value)`. Snapshots live in parity/snapshots/ and are
    committed, so a Rust run needs no Python run first."""
    path = SNAPSHOTS / request.module.__name__ / f"{request.node.name}.json"
    recorded: dict = {}
    expected = json.loads(path.read_text()) if path.exists() else None

    def check(label: str, value) -> None:
        # Through JSON, as the snapshot was: database rows' tuples become lists.
        value = _normalize(json.loads(json.dumps(value, default=str)))
        if SERVER == "python":
            recorded[label] = value
            return
        assert expected is not None, f"no snapshot {path}; run PARITY_SERVER=python first"
        assert label in expected, f"{label!r} not in {path}"
        assert value == expected[label], label
        assert (mismatch := _type_mismatch(value, expected[label])) is None, f"{label}: {mismatch}"

    yield check
    if SERVER == "python" and recorded:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(recorded, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


def set_setting(db: psycopg.Connection, key: str, value) -> None:
    """An instance setting, as the group settings page would store it."""
    db.execute(
        "INSERT INTO instance_setting (key, value) VALUES (%s, %s::jsonb)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


_PY_TASK = """
import sys
from enc0re.worker.main import core_tasks
job = {key: job for key, _, job in core_tasks()}[sys.argv[1]]
result = job()
if isinstance(result, str):
    sys.exit(result)
"""


def run_task(key: str) -> None:
    """Run one core worker task once, as the worker's pass would.

    The Python core runs the task's function; the Rust core `worker --task`."""
    env = server_env(0)
    if SERVER == "python":
        args = ["uv", "run", "--project", str(ROOT / "backend"), "python", "-c", _PY_TASK, key]
    else:
        args = [*command("worker", "--no-migrate", "--task", key)]
    done = subprocess.run(args, env=env, cwd=ROOT / "parity", capture_output=True, text=True)
    assert done.returncode == 0, f"task {key} failed:\n{done.stdout}\n{done.stderr}"


def answer(r: httpx.Response) -> list:
    """[status, body] for a snapshot. FastAPI's 422 entries also carry `ctx`
    and `input`; browser routes compare only type, loc and msg. An empty body
    (204) is None."""
    body = r.json() if r.content else None
    if r.status_code == 422 and isinstance(body, dict) and isinstance(body.get("detail"), list):
        body = {**body, "detail": [
            {k: v for k, v in e.items() if k in ("type", "loc", "msg")} if isinstance(e, dict) else e
            for e in body["detail"]]}
    return [r.status_code, body]


# ------------------------------------------------- documented event shapes
#
# Every event a test makes the core write is checked against
# docs/reference/contracts/completion-event.md and the adapter test kit's
# sample_event, so the contract page, the kit and the core cannot drift apart.

EVENT_DOC = ROOT / "docs" / "reference" / "contracts" / "completion-event.md"
# The envelope alone: events a test inserted itself (test_consumers.py).
ENVELOPE = {"event_id", "type", "version", "occurred_at"}
EVENT_TYPES_SEEN: set[str] = set()


def documented_examples() -> dict[str, list[dict]]:
    """The page's ```json blocks by event type (API examples there are ```js)."""
    out: dict[str, list[dict]] = {}
    for block in re.findall(r"```json\n(.*?)```", EVENT_DOC.read_text("utf-8"), re.S):
        example = json.loads(block)
        out.setdefault(example["type"], []).append(example)
    return out


# Objects keyed by data (a reason, a source, a status), not by field names.
FREE_MAPS = {"reasons", "sources", "counts"}


def same_shape(real, other, key: str | None = None) -> bool:
    """Same keys at every level; null matches any type (fields that may be null)."""
    if real is None or other is None:
        return True
    if isinstance(real, dict) or isinstance(other, dict):
        if not (isinstance(real, dict) and isinstance(other, dict)):
            return False
        if key in FREE_MAPS:
            return all(type(v) is int for v in [*real.values(), *other.values()])
        return real.keys() == other.keys() and all(same_shape(real[k], other[k], k) for k in real)
    return type(real) is type(other)


def shape_problem(payload: dict, examples: dict[str, list[dict]]) -> str | None:
    """Why a real event differs from the page and the kit, or None."""
    from enc0re_testkit import sample_event

    kind = payload["type"]
    if kind not in examples:
        return f"{kind}: no example in {EVENT_DOC.name}"
    if not any(same_shape(payload, ex) for ex in examples[kind]):
        # The kit's manual variant covers documented optional parts (no
        # `claim` in an ops.claim_review the matcher found no claim for).
        if not same_shape(payload, sample_event(event_type=kind, manual=True)):
            return f"{kind}: differs from the documented example: {json.dumps(payload)}"
    if not any(same_shape(payload, sample_event(event_type=kind, manual=m)) for m in (False, True)):
        return f"{kind}: differs from the test kit's sample_event: {json.dumps(payload)}"
    return None


@pytest.fixture(autouse=True)
def _documented_events(_clean) -> Iterator[None]:
    yield
    with psycopg.connect(db_url(DB_NAME)) as conn:
        payloads = [p for (p,) in conn.execute("SELECT payload FROM outbox_event")]
    examples = documented_examples()
    for payload in payloads:
        if set(payload) <= ENVELOPE:
            continue
        EVENT_TYPES_SEEN.add(payload["type"])
        assert (problem := shape_problem(payload, examples)) is None, problem


def pytest_sessionfinish(session, exitstatus) -> None:
    """A whole-suite run must have produced every documented type at least once."""
    config = session.config
    whole = not config.option.keyword and not config.option.markexpr and config.args in (
        [], [str(ROOT / "parity" / "tests")], ["tests"]
    )
    if not whole or config.option.collectonly or exitstatus != 0 or session.testsfailed:
        return
    missing = set(documented_examples()) - EVENT_TYPES_SEEN
    if missing:
        print(f"\nNo test produced these documented event types: {sorted(missing)}")
        session.exitstatus = 1
