"""Command line entry point: `enc0re <command>`.

enc0re --version               print the core version
enc0re check                   refuse to start with a missing or incompatible extension
enc0re extensions              list installed extensions and their compatibility
enc0re migrate                 apply database migrations
enc0re web [--host H --port P] check extensions, migrate, run the web server
enc0re worker                  check extensions, migrate, run the background worker
enc0re create-admin NAME       create an Admin account (prompts for password)
enc0re create-manager NAME     create a Manager, or the first Admin on an empty database
enc0re disable-user NAME       deactivate an account and revoke access
enc0re enable-user NAME        reactivate an account
enc0re reset-password NAME     set a new password for an active account
enc0re promote-admin NAME      promote an existing active account to Admin
enc0re import-members FILE     create accounts from a CSV (--dry-run to check)
enc0re import-contribution FILE  add dated contribution entries from a CSV (--dry-run)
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


def _store_logs(component: str) -> None:
    """Also keep warnings and errors in the database for Settings → Logs."""
    from enc0re import logs

    logs.install(component, logging.getLevelNamesMapping()[get_config().log_db_level])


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


def _prepare(args) -> int:
    """What `web` and `worker` do before starting: the same as `check` then `migrate`.

    Migrations are serialized by an advisory lock, so web and worker can start
    together. --no-migrate skips both, for operators who run them separately.
    """
    if args.no_migrate:
        return 0
    return cmd_check(args) or cmd_migrate(args)


def cmd_web(args) -> int:
    if code := _prepare(args):
        return code
    import uvicorn

    _store_logs("web")
    uvicorn.run(
        "enc0re.web.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        # Invite and reset links contain bearer credentials in their paths.
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("ENC0RE_FORWARDED_ALLOW_IPS", "127.0.0.1"),
        log_level=get_config().log_level.lower(),
    )
    return 0


def cmd_worker(args) -> int:
    if code := _prepare(args):
        return code
    from enc0re.worker.main import run_forever

    _store_logs("worker")
    run_forever()
    return 0


def cmd_create_user(args) -> int:
    from sqlalchemy import func, select

    from enc0re import activity
    from enc0re.auth.access import lock_member_access
    from enc0re.auth.passwords import hash_password, password_problem
    from enc0re.db import session_scope
    from enc0re.models import User

    password = os.environ.get("ENC0RE_NEW_PASSWORD") or getpass.getpass("Password: ")
    if problem := password_problem(password):
        print(problem, file=sys.stderr)
        return 2
    password_hash = hash_password(password)
    with session_scope() as db:
        lock_member_access(db)
        exists = db.scalar(
            select(User.id).where(func.lower(User.username) == args.username.lower())
        )
        if exists:
            print(f"user {args.username!r} already exists", file=sys.stderr)
            return 1
        empty = db.scalar(select(User.id).limit(1)) is None
        role = "admin" if empty or args.command == "create-admin" else "manager"
        user = User(username=args.username, password_hash=password_hash, role=role)
        db.add(user)
        if user.is_admin:
            db.flush()
            activity.record(db, None, "member.admin_created", activity.member_target(user))
    print(f"{role} {args.username!r} created")
    return 0


def cmd_promote_admin(args) -> int:
    from sqlalchemy import func, select

    from enc0re import activity
    from enc0re.auth.access import lock_member_access, set_member_access
    from enc0re.db import session_scope
    from enc0re.models import User

    with session_scope() as db:
        lock_member_access(db)
        user = db.scalar(select(User).where(func.lower(User.username) == args.username.lower()))
        if user is None or not user.is_active:
            print(f"no active account {args.username!r}", file=sys.stderr)
            return 1
        if not user.is_admin:
            activity.record(
                db,
                None,
                "member.role_changed",
                activity.member_target(user),
                changes={"role": [user.role, "admin"]},
            )
            set_member_access(db, user, role="admin", active=True)
        username = user.username
    print(f"{username!r} is an Admin")
    return 0


def cmd_set_user_active(args) -> int:
    from sqlalchemy import func, select

    from enc0re import activity
    from enc0re.auth.access import has_other_active_admin, lock_member_access, set_member_access
    from enc0re.db import session_scope
    from enc0re.models import User

    active = args.command == "enable-user"
    state = "enabled" if active else "disabled"
    with session_scope() as db:
        lock_member_access(db)
        user = db.scalar(select(User).where(func.lower(User.username) == args.username.lower()))
        if user is None:
            print(f"no user {args.username!r}", file=sys.stderr)
            return 1
        if user.is_active == active:
            print(f"{user.username!r} is already {state}")
            return 0
        if not active and user.is_admin and not has_other_active_admin(db, user):
            print("The group must keep at least one active Admin.", file=sys.stderr)
            return 1
        action = "member.reactivated" if active else "member.deactivated"
        activity.record(db, None, action, activity.member_target(user))
        set_member_access(db, user, role=user.role, active=active)
    print(f"{args.username!r} {state}")
    return 0


def cmd_reset_password(args) -> int:
    from sqlalchemy import func, select

    from enc0re import activity
    from enc0re.auth.access import lock_member_access, revoke_member_credentials
    from enc0re.auth.passwords import hash_password, password_problem
    from enc0re.db import session_scope
    from enc0re.models import User

    password = getpass.getpass("New password: ")
    if problem := password_problem(password):
        print(problem, file=sys.stderr)
        return 2
    if password != getpass.getpass("Confirm new password: "):
        print("passwords do not match", file=sys.stderr)
        return 2
    password_hash = hash_password(password)
    with session_scope() as db:
        lock_member_access(db)
        user = db.scalar(select(User).where(func.lower(User.username) == args.username.lower()))
        if user is None or not user.is_active:
            print(f"no active account {args.username!r}", file=sys.stderr)
            return 1
        user.password_hash = password_hash
        revoke_member_credentials(db, user)
        activity.record(db, None, "member.password_reset", activity.member_target(user))
    print(f"password reset for {args.username!r}")
    return 0


def cmd_reset_two_factor(args) -> int:
    """Recover an account when no Admin is available to reset it."""
    from sqlalchemy import func, select

    from enc0re.auth.access import lock_member_access, revoke_member_credentials
    from enc0re.auth.totp import turn_off
    from enc0re.db import session_scope
    from enc0re.models import User

    with session_scope() as db:
        lock_member_access(db)
        user = db.scalar(select(User).where(func.lower(User.username) == args.username.lower()))
        if user is None:
            print(f"no user {args.username!r}", file=sys.stderr)
            return 1
        if not user.two_factor_enabled:
            print(f"two-factor login is already off for {user.username!r}")
            return 0
        turn_off(db, user)
        revoke_member_credentials(db, user)
    print(f"two-factor login turned off for {args.username!r}; they are signed out everywhere")
    return 0


def _read_input(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as f:
        return f.read()


def cmd_import_members(args) -> int:
    from enc0re.db import session_scope
    from enc0re.imports import ImportProblems, import_members, read_members

    try:
        rows = read_members(_read_input(args.file))
        with session_scope() as db:
            result = import_members(db, rows, dry_run=args.dry_run)
            if args.dry_run:
                db.rollback()
    except ImportProblems as e:
        print("\n".join(e.problems), file=sys.stderr)
        print("nothing imported", file=sys.stderr)
        return 1
    verb = "would create" if args.dry_run else "created"
    print(f"{verb} {len(result.created)} account(s): {', '.join(result.created) or '-'}")
    if result.skipped:
        print(f"skipped {len(result.skipped)} that already exist: {', '.join(result.skipped)}")
    if result.created and not args.dry_run:
        print("Their passwords are unknown: send each a password reset link from Members.")
    return 0


def cmd_import_contribution(args) -> int:
    from enc0re.db import session_scope
    from enc0re.imports import (
        ImportProblems,
        import_contribution,
        member_totals,
        read_contribution,
    )
    from enc0re.models import User

    try:
        rows = read_contribution(_read_input(args.file))
        with session_scope() as db:
            result = import_contribution(db, rows, dry_run=args.dry_run)
            db.flush()
            names = {
                u.username: u.id for u in db.query(User).filter(User.username.in_(result.added))
            }
            totals = member_totals(db, names.values())
            if args.dry_run:
                db.rollback()
    except ImportProblems as e:
        print("\n".join(e.problems), file=sys.stderr)
        print("nothing imported", file=sys.stderr)
        return 1

    def num(value) -> str:
        text = f"{value:f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    verb = "would add" if args.dry_run else "added"
    for name, t in sorted(result.added.items(), key=lambda kv: kv[0].lower()):
        line = (
            f"{name}: {verb} {t.entries} entries,"
            f" {num(t.active)} active and {num(t.all_time)} all-time"
        )
        if not args.dry_run:
            active, all_time = totals.get(names[name], (0, 0))
            line += f" (now {num(active)} active, {num(all_time)} all-time)"
        print(line)
    if result.skipped:
        print(f"skipped {result.skipped} entries imported before")
    if not result.added:
        print("nothing to add")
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


def _print_status(status) -> None:
    ext = status.extension
    state = "enabled" if status.enabled else "disabled"
    health = "ok" if status.ok else "PROBLEM"
    version = ext.version if ext else "-"
    print(f"{status.id} {version}  {state}  {health}")
    if ext:
        print(f"  {ext.name}")
        caps = ", ".join(f"{c.name} {c.contract}" for c in ext.capabilities.values())
        print(f"  capabilities: {caps}")
        for f in ext.config:
            flags = ", ".join([f.type] + [k for k in ("required", "secret") if getattr(f, k)])
            state = "set" if os.environ.get(f.name) else "not set"
            print(f"  setting {f.name} ({flags}): {state}")
    for problem in status.problems:
        print(f"  problem: {problem}")
    for warning in status.warnings:
        print(f"  warning: {warning}")


def cmd_extensions(_args) -> int:
    from enc0re.extensions import ENTRY_POINT_GROUP, inspect

    statuses = inspect(include_disabled=True)
    if not statuses:
        print(f"No extensions installed (entry point group {ENTRY_POINT_GROUP}).")
    for status in statuses:
        _print_status(status)
    return 0


def cmd_check(_args) -> int:
    from enc0re.extensions import inspect
    from enc0re.version import CONTRACTS

    statuses = inspect()
    for status in statuses:
        if not status.ok or status.warnings:
            _print_status(status)
    bad = [s.id for s in statuses if not s.ok]
    if bad:
        print(f"enc0re {__version__}: cannot start, extension problems: {', '.join(bad)}")
        return 1
    supported = "; ".join(f"{k} {', '.join(v)}" for k, v in CONTRACTS.items())
    print(f"enc0re {__version__}: {len(statuses)} enabled extension(s) compatible ({supported})")
    return 0


def main(argv: list[str] | None = None) -> int:
    _logging()
    parser = argparse.ArgumentParser(prog="enc0re")
    parser.add_argument("--version", action="version", version=f"enc0re {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check").set_defaults(func=cmd_check)
    sub.add_parser("extensions").set_defaults(func=cmd_extensions)
    sub.add_parser("migrate").set_defaults(func=cmd_migrate)
    web = sub.add_parser("web")
    web.add_argument("--host", default="0.0.0.0")
    web.add_argument("--port", type=int, default=8080)
    worker = sub.add_parser("worker")
    for p in (web, worker):
        p.add_argument(
            "--no-migrate",
            action="store_true",
            help="start without checking extensions or applying migrations",
        )
    web.set_defaults(func=cmd_web)
    worker.set_defaults(func=cmd_worker)
    for command in ("create-admin", "create-manager"):
        create = sub.add_parser(command)
        create.add_argument("username")
        create.set_defaults(func=cmd_create_user)
    for command, help_text in (
        ("disable-user", "deactivate an account and revoke access"),
        ("enable-user", "reactivate an account"),
    ):
        status_parser = sub.add_parser(command, help=help_text)
        status_parser.add_argument("username")
        status_parser.set_defaults(func=cmd_set_user_active)
    promote = sub.add_parser("promote-admin")
    promote.add_argument("username")
    promote.set_defaults(func=cmd_promote_admin)
    reset = sub.add_parser("reset-password", help="set a new password for an active account")
    reset.add_argument("username")
    reset.set_defaults(func=cmd_reset_password)
    r2 = sub.add_parser("reset-two-factor", help="turn off a member's two-factor login")
    r2.add_argument("username")
    r2.set_defaults(func=cmd_reset_two_factor)
    for command, func, help_text in (
        ("import-members", cmd_import_members, "create accounts from a CSV (another site's)"),
        (
            "import-contribution",
            cmd_import_contribution,
            "add dated contribution entries from a CSV (another site's points)",
        ),
    ):
        imp = sub.add_parser(command, help=help_text)
        imp.add_argument("file", help="CSV file, or - for standard input")
        imp.add_argument("--dry-run", action="store_true", help="check and report; change nothing")
        imp.set_defaults(func=func)
    sub.add_parser("catalog-refresh").set_defaults(func=cmd_catalog_refresh)
    rp = sub.add_parser("reparse")
    rp.add_argument("--unresolved", action="store_true", help="only sightings in review")
    rp.set_defaults(func=cmd_reparse)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
