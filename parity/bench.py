"""Throughput and latency of one core, on a seeded database.

    uv run python bench.py python           # the Python core, as `enc0re web` runs it
    uv run python bench.py rust             # core/target/release/enc0re (build it first)
    uv run python bench.py rust --requests 2000 --concurrency 32

Each run makes its own database (enc0re_bench_<core>), seeds a catalog of
20,000 titles with releases and claims, starts the server, and measures:
browse, search, claim check, login (one Argon2 check each), and ingest
batches of 500 sightings. It prints one line per scenario: requests per
second and latency percentiles.

The two cores run as deployed: Python is one uvicorn process, Rust one
multi-threaded process. Measure each with the other stopped.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import itertools
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).parent / "tests"))
from conftest import PASSWORD, PASSWORD_HASH, ROOT, free_port  # noqa: E402

ADMIN_URL = os.environ.get("ENC0RE_TEST_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
TOKEN = "cs_bench-token"
WORDS = ["night", "dune", "river", "star", "house", "city", "dark", "love", "war", "girl", "man", "last"]


def db_url(name: str) -> str:
    return ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"


def command(core: str, *args: str) -> list[str]:
    if core == "python":
        return ["uv", "run", "--project", str(ROOT / "backend"), "enc0re", *args]
    binary = ROOT / "core" / "target" / "release" / "enc0re"
    if not binary.exists():
        sys.exit(f"build the release binary first: {binary} is missing")
    return [str(binary), *args]


def seed(url: str) -> None:
    """20,000 titles (5,000 series with 3 seasons), releases, claims, members."""
    rng = random.Random(7)
    with psycopg.connect(url, autocommit=True) as db:
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, popularity)"
            " SELECT 'movie', n, 'The Movie ' || n, make_date(1950 + n % 75, 1 + n % 12, 1), (n * 7919 % 1000) / 10.0"
            " FROM generate_series(1, 15000) n"
        )
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, popularity)"
            " SELECT 'tv', n, 'Series ' || n, make_date(1980 + n % 45, 1 + n % 12, 1), (n * 104729 % 1000) / 10.0"
            " FROM generate_series(1, 5000) n"
        )
        # Searchable words in titles.
        for word in WORDS:
            ids = rng.sample(range(1, 15001), 150)
            db.execute("UPDATE catalog_title SET title = title || ' ' || %s WHERE media_type = 'movie' AND tmdb_id = ANY(%s)",
                       (word.title(), ids))
        db.execute(
            "INSERT INTO catalog_season (series_id, season_number, name, air_date, episode_count)"
            " SELECT n, s, 'Season ' || s, make_date(1980 + n % 45, 3, 1), 10"
            " FROM generate_series(1, 5000) n, generate_series(1, 3) s"
        )
        db.execute(
            "INSERT INTO catalog_title_genre (media_type, genre_id, tmdb_id)"
            " SELECT 'movie', 18 + n % 3, n FROM generate_series(1, 15000) n"
        )
        db.execute(
            "INSERT INTO app_user (username, password_hash, role) SELECT 'member' || n, %s, 'member'"
            " FROM generate_series(1, 50) n",
            (PASSWORD_HASH,),
        )
        db.execute("INSERT INTO app_user (username, password_hash, role) VALUES ('bench', %s, 'admin')", (PASSWORD_HASH,))
        db.execute(
            "INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot)"
            " SELECT 'movie', n, 'res=1080p', 'x' FROM generate_series(1, 15000, 3) n"
        )
        db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot)"
            " SELECT (SELECT id FROM app_user WHERE username = 'member' || (1 + n % 50)), 'movie', n,"
            " 'res=2160p', 'x' FROM generate_series(2, 15000, 7) n"
        )
        db.execute(
            "INSERT INTO release_source (name, label, mode, token_hash) VALUES ('bench', 'Bench', 'trusted', %s)",
            (hashlib.sha256(TOKEN.encode()).hexdigest(),),
        )
        db.execute(
            "INSERT INTO instance_setting (key, value) VALUES ('claims.scopes', '[\"movie\", \"season\"]')"
            " ON CONFLICT (key) DO NOTHING"
        )
        db.execute("ANALYZE")


def server_env(name: str, port: int) -> dict[str, str]:
    return {
        **os.environ,
        "ENC0RE_DATABASE_URL": db_url(name),
        "ENC0RE_CATALOG_DATABASE_URL": "postgresql://catalog.invalid/tmdb",
        "ENC0RE_SECURE_COOKIES": "false",
        "ENC0RE_FRONTEND_DIR": "",
        "ENC0RE_DOCS_PATH": "",
        "ENC0RE_LOG_LEVEL": "WARNING",
        "ENC0RE_FORWARDED_ALLOW_IPS": "127.0.0.1",
        "ENC0RE_MEDIA_DIR": str(ROOT / "parity" / ".media-bench"),
    }


def tree_rss_kib(pid: int) -> int:
    """Resident memory of a process and its descendants (Linux)."""
    children: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            children.setdefault(int(fields[1]), []).append(int(stat.parent.name))
        except (OSError, IndexError, ValueError):
            continue
    total, todo = 0, [pid]
    while todo:
        p = todo.pop()
        todo += children.get(p, [])
        try:
            for line in Path(f"/proc/{p}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            pass
    return total


_addresses = itertools.count(1)


def address() -> str:
    n = next(_addresses)
    return f"198.19.{n // 250 % 250}.{n % 250 + 1}"


async def measure(label: str, make_request, requests: int, concurrency: int) -> None:
    latencies: list[float] = []
    failures = 0
    queue = iter(range(requests))

    async def worker():
        nonlocal failures
        for i in queue:
            start = time.perf_counter()
            r = await make_request(i)
            latencies.append(time.perf_counter() - start)
            if r.status_code >= 400:
                failures += 1

    start, cpu = time.perf_counter(), time.process_time()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    wall = time.perf_counter() - start
    # Near 100% means the client, not the server, sets the pace.
    client_busy = (time.process_time() - cpu) / wall * 100
    q = statistics.quantiles(latencies, n=100)
    print(f"{label:<14} {requests:>6} req  c={concurrency:<3} {requests / wall:>9.1f} req/s"
          f"   p50 {q[49] * 1000:>8.1f} ms   p95 {q[94] * 1000:>8.1f} ms   p99 {q[98] * 1000:>8.1f} ms"
          f"   client {client_busy:>3.0f}%"
          + (f"   {failures} failed" if failures else ""), flush=True)


async def run(base: str, requests: int, concurrency: int) -> None:
    limits = httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency * 2)
    async with httpx.AsyncClient(base_url=base, limits=limits, timeout=120,
                                 headers={"X-Forwarded-For": address()}) as client:
        r = await client.post("/api/auth/login", json={"username": "bench", "password": PASSWORD},
                              headers={"X-CSRF-Token": "anonymous"})
        r.raise_for_status()
        client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        rng = random.Random(11)

        async def browse(i):
            params = {"media_type": rng.choice(["movie", "tv"]), "variant": rng.choice(["res=1080p", "res=2160p"]),
                      "page": 1 + i % 20}
            return await client.get("/api/browse", params=params)

        async def search(i):
            return await client.get("/api/search", params={"q": rng.choice(WORDS)})

        async def check(i):
            return await client.get("/api/claims/check", params={
                "media_type": "movie", "tmdb_id": 1 + (i * 37) % 15000, "variant_key": "res=1080p"})

        # Logins set session cookies: keep them away from the benchmark's own session.
        logins = httpx.AsyncClient(base_url=base, limits=limits, timeout=120)

        async def login(i):
            logins.cookies.clear()
            return await logins.post("/api/auth/login", json={"username": f"member{1 + i % 50}", "password": PASSWORD},
                                     headers={"X-CSRF-Token": "anonymous", "X-Forwarded-For": address()})

        batch_no = itertools.count()

        async def ingest(i):
            n = next(batch_no)
            body = {"contract": "1.0", "sightings": [
                {"source_item_id": f"b{n}-{k}", "raw_name": f"The.Movie.{1 + (n * 500 + k) % 15000}.2020.1080p.BluRay-GRP",
                 "published_at": "2026-01-02T03:04:05Z", "external_ids": {"tmdb": {"media_type": "movie", "id": 1 + (n * 500 + k) % 15000}}}
                for k in range(500)
            ]}
            return await client.post("/api/ingest/v1/sightings", json=body, headers={"Authorization": f"Bearer {TOKEN}"})

        # Warm up connections and caches, and check that a batch is taken whole.
        await asyncio.gather(*(browse(i) for i in range(concurrency)))
        first = (await ingest(0)).json()
        counts = {k: v for k, v in first.items() if isinstance(v, int)}
        print(f"one ingest batch: {counts}", flush=True)
        await measure("browse", browse, requests, concurrency)
        await measure("search", search, requests, concurrency)
        await measure("claim check", check, requests, concurrency)
        await measure("login", login, max(50, requests // 20), min(concurrency, 8))
        await measure("ingest x500", ingest, max(20, requests // 50), min(concurrency, 4))
        await logins.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("core", choices=["python", "rust"])
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--concurrency", type=int, default=16)
    args = parser.parse_args()

    name = f"enc0re_bench_{args.core}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    port = free_port()
    env = server_env(name, port)
    subprocess.run(command(args.core, "migrate"), env=env, cwd=ROOT / "parity", check=True, capture_output=True)
    seed(db_url(name))
    log = open(ROOT / "parity" / f".bench-{args.core}.log", "w")
    proc = subprocess.Popen(command(args.core, "web", "--host", "127.0.0.1", "--port", str(port), "--no-migrate"),
                            env=env, cwd=ROOT / "parity", stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{base}/api/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                sys.exit(f"the {args.core} server did not start; see parity/.bench-{args.core}.log")
            time.sleep(0.2)
        idle = tree_rss_kib(proc.pid)
        print(f"{args.core}: {args.requests} requests per scenario, concurrency {args.concurrency}", flush=True)
        asyncio.run(run(base, args.requests, args.concurrency))
        print(f"memory: {idle / 1024:.0f} MiB idle, {tree_rss_kib(proc.pid) / 1024:.0f} MiB after", flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
