"""Command line entry point: `enc0re <command>`.

enc0re --version               print the core version
enc0re migrate                 apply database migrations
enc0re web [--host H --port P] run the web server
enc0re worker                  run the background worker
enc0re create-manager NAME     create a manager account (prompts for password)
enc0re catalog-refresh         refresh the catalog projection now
enc0re reparse [--unresolved]  match stored sightings again (after a parser fix)
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

from enc0re import __version__
from enc0re.config import get_config


def _logging() -> None:
    logging.basicConfig(
        level=get_config().log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def cmd_migrate(_args) -> int:
    from enc0re.migrate import upgrade

    upgrade()
    print("database is up to date")

    from enc0re.branding import seed_from_env
    from enc0re.db import session_scope

    with session_scope() as db:
        seeded = seed_from_env(db)
    if seeded:
        print("branding seeded from environment:", ", ".join(seeded))
    return 0


def cmd_web(args) -> int:
    import uvicorn

    uvicorn.run(
        "enc0re.web.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("ENC0RE_FORWARDED_ALLOW_IPS", "127.0.0.1"),
        log_level=get_config().log_level.lower(),
    )
    return 0


def cmd_worker(_args) -> int:
    from enc0re.worker.main import run_forever

    run_forever()
    return 0


def cmd_create_manager(args) -> int:
    from sqlalchemy import func, select

    from enc0re.auth.passwords import hash_password, password_problem
    from enc0re.db import session_scope
    from enc0re.models import User

    password = os.environ.get("ENC0RE_NEW_PASSWORD") or getpass.getpass("Password: ")
    if problem := password_problem(password):
        print(problem, file=sys.stderr)
        return 2
    with session_scope() as db:
        exists = db.scalar(
            select(User.id).where(func.lower(User.username) == args.username.lower())
        )
        if exists:
            print(f"user {args.username!r} already exists", file=sys.stderr)
            return 1
        db.add(User(username=args.username, password_hash=hash_password(password), role="manager"))
    print(f"manager {args.username!r} created")
    return 0


def cmd_catalog_refresh(_args) -> int:
    from enc0re.catalog.sync import refresh_catalog

    stats = refresh_catalog()
    print(stats if stats else "another refresh is already running")
    return 0


def cmd_reparse(args) -> int:
    from enc0re.db import session_scope
    from enc0re.matching.queue import requeue

    statuses = ("unresolved",) if args.unresolved else ("unresolved", "ignored", "matched")
    with session_scope() as db:
        count = requeue(db, statuses=statuses)
    print(f"{count} sightings queued for matching; the worker picks them up")
    return 0


def main(argv: list[str] | None = None) -> int:
    _logging()
    parser = argparse.ArgumentParser(prog="enc0re")
    parser.add_argument("--version", action="version", version=f"enc0re {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate").set_defaults(func=cmd_migrate)
    web = sub.add_parser("web")
    web.add_argument("--host", default="0.0.0.0")
    web.add_argument("--port", type=int, default=8080)
    web.set_defaults(func=cmd_web)
    sub.add_parser("worker").set_defaults(func=cmd_worker)
    cm = sub.add_parser("create-manager")
    cm.add_argument("username")
    cm.set_defaults(func=cmd_create_manager)
    sub.add_parser("catalog-refresh").set_defaults(func=cmd_catalog_refresh)
    rp = sub.add_parser("reparse")
    rp.add_argument("--unresolved", action="store_true", help="only sightings in review")
    rp.set_defaults(func=cmd_reparse)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
