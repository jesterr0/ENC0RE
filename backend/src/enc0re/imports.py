"""Bring members and contribution history over from another site (CSV).

`enc0re import-members` and `enc0re import-contribution` read these files. Each
file is checked whole first: one bad row and nothing is written, with every
problem listed by line. Rows already imported are skipped, so a file can be run
again after fixing it.

Members (header: username, email, role, joined_at; only username required):
    imported accounts get a password nobody knows. An Admin sends each one a
    password reset link (Members), which sets their own.

Contribution (header: member, points, earned_at, reason): each row becomes an
    adjustment earned at `earned_at`. It counts and falls off like any entry, so
    a row older than the window counts toward all-time points only.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re import activity
from enc0re.auth.access import lock_member_access
from enc0re.auth.passwords import hash_password
from enc0re.contribution import Settings, adjust
from enc0re.models import ContributionEntry, User
from enc0re.models.users import EMAIL_PATTERN, USERNAME_PATTERN

MAX_IMPORT_POINTS = Decimal(100_000)
MAX_REASON = 500
IMPORT_ROLES = ("member", "manager")


class ImportProblems(Exception):
    """The file can't be imported; `problems` lists each one by line."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def _rows(text: str, required: set[str], allowed: set[str]) -> Iterable[tuple[int, dict]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    header = {h.strip() for h in reader.fieldnames or []}
    if missing := required - header:
        raise ImportProblems([f"header: missing column(s) {', '.join(sorted(missing))}"])
    if unknown := header - allowed:
        raise ImportProblems([f"header: unknown column(s) {', '.join(sorted(unknown))}"])
    for row in reader:
        values = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        if any(values.values()):
            yield reader.line_num, values


def parse_time(value: str) -> datetime:
    """ISO date or date and time. A date is midnight UTC; no offset means UTC."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        parsed = datetime.combine(date.fromisoformat(value), time())
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _lower_names(db: Session) -> dict[str, User]:
    return {u.username.lower(): u for u in db.scalars(select(User))}


# ---------------------------------------------------------------- members


@dataclass
class MemberRow:
    line: int
    username: str
    email: str | None
    role: str
    joined_at: datetime | None


@dataclass
class MemberResult:
    created: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # already exist


def read_members(text: str) -> list[MemberRow]:
    rows: list[MemberRow] = []
    problems: list[str] = []
    seen: set[str] = set()
    now = datetime.now(UTC)
    for line, v in _rows(text, {"username"}, {"username", "email", "role", "joined_at"}):
        name, email, role = v["username"], v.get("email") or None, v.get("role") or "member"
        if not re.match(USERNAME_PATTERN, name):
            problems.append(f"line {line}: username {name!r} must be 2-64 letters, digits, _ . -")
        elif name.lower() in seen:
            problems.append(f"line {line}: username {name!r} is listed twice")
        seen.add(name.lower())
        if email and (len(email) > 254 or not re.match(EMAIL_PATTERN, email)):
            problems.append(f"line {line}: {email!r} is not an email address")
        if role not in IMPORT_ROLES:
            problems.append(f"line {line}: role must be member or manager, not {role!r}")
        joined = None
        if v.get("joined_at"):
            try:
                joined = parse_time(v["joined_at"])
            except ValueError:
                problems.append(f"line {line}: joined_at {v['joined_at']!r} is not a date")
            else:
                if joined > now:
                    problems.append(f"line {line}: joined_at is in the future")
        rows.append(MemberRow(line, name, email, role, joined))
    if problems:
        raise ImportProblems(problems)
    return rows


def import_members(db: Session, rows: list[MemberRow], *, dry_run: bool = False) -> MemberResult:
    lock_member_access(db)
    existing = _lower_names(db)
    result = MemberResult()
    for row in rows:
        if row.username.lower() in existing:
            result.skipped.append(existing[row.username.lower()].username)
            continue
        result.created.append(row.username)
        if dry_run:
            continue
        user = User(
            username=row.username,
            email=row.email,
            role=row.role,
            # Nobody knows it: the member sets their own from a reset link.
            password_hash=hash_password(secrets.token_urlsafe(32)),
        )
        if row.joined_at:
            user.created_at = row.joined_at
        db.add(user)
        db.flush()
        activity.record(db, None, "member.imported", activity.member_target(user), role=row.role)
    return result


# ---------------------------------------------------------------- contribution


@dataclass
class EntryRow:
    line: int
    member: str
    points: Decimal
    earned_at: datetime
    reason: str


@dataclass
class MemberTotals:
    username: str
    entries: int = 0
    active: Decimal = Decimal(0)
    all_time: Decimal = Decimal(0)


@dataclass
class ContributionResult:
    added: dict[str, MemberTotals] = field(default_factory=dict)
    skipped: int = 0  # already imported


def read_contribution(text: str) -> list[EntryRow]:
    rows: list[EntryRow] = []
    problems: list[str] = []
    now = datetime.now(UTC)
    columns = {"member", "points", "earned_at", "reason"}
    for line, v in _rows(text, columns, columns):
        points = earned = None
        try:
            points = Decimal(v["points"])
            if not points.is_finite() or points == 0 or abs(points) > MAX_IMPORT_POINTS:
                raise InvalidOperation
            points = points.quantize(Decimal("0.01"))
        except InvalidOperation:
            problems.append(
                f"line {line}: points {v['points']!r} must be a non-zero number"
                f" up to ±{MAX_IMPORT_POINTS}"
            )
        try:
            earned = parse_time(v["earned_at"])
            if earned > now:
                problems.append(f"line {line}: earned_at is in the future")
        except ValueError:
            problems.append(f"line {line}: earned_at {v['earned_at']!r} is not a date")
        if not v["member"]:
            problems.append(f"line {line}: member is empty")
        if not v["reason"] or len(v["reason"]) > MAX_REASON:
            problems.append(f"line {line}: reason must be 1-{MAX_REASON} characters")
        if points is not None and earned is not None:
            rows.append(EntryRow(line, v["member"], points, earned, v["reason"]))
    if problems:
        raise ImportProblems(problems)
    return rows


def import_contribution(
    db: Session, rows: list[EntryRow], *, dry_run: bool = False
) -> ContributionResult:
    members = _lower_names(db)
    if unknown := sorted(
        {f"line {r.line}: no member {r.member!r}" for r in rows if r.member.lower() not in members}
    ):
        raise ImportProblems(unknown)
    # What is already there: an identical adjustment (member, points, time,
    # reason) was imported before and is skipped.
    ids = {members[r.member.lower()].id for r in rows}
    existing = set(
        db.execute(
            select(
                ContributionEntry.member_id,
                ContributionEntry.points,
                ContributionEntry.earned_at,
                ContributionEntry.reason,
            ).where(ContributionEntry.kind == "adjustment", ContributionEntry.member_id.in_(ids))
        ).all()
    )
    cutoff = datetime.now(UTC) - Settings.load(db).window
    result = ContributionResult()
    per_member: dict[int, list[EntryRow]] = defaultdict(list)
    for row in rows:
        user = members[row.member.lower()]
        key = (user.id, row.points, row.earned_at, row.reason)
        if key in existing:
            result.skipped += 1
            continue
        existing.add(key)
        totals = result.added.setdefault(user.username, MemberTotals(user.username))
        totals.entries += 1
        totals.all_time += row.points
        if row.earned_at > cutoff:
            totals.active += row.points
        per_member[user.id].append(row)
    if dry_run:
        return result
    for member_id, member_rows in per_member.items():
        for row in member_rows:
            adjust(db, member_id, row.points, row.reason, None, row.earned_at)
        user = db.get(User, member_id)
        activity.record(
            db,
            None,
            "contribution.imported",
            activity.member_target(user),
            entries=len(member_rows),
            points=sum((r.points for r in member_rows), Decimal(0)),
        )
    return result


def member_totals(db: Session, member_ids: Iterable[int]) -> dict[int, tuple[Decimal, Decimal]]:
    """(active, all-time) points per member, as the contribution pages count them."""
    cutoff = datetime.now(UTC) - Settings.load(db).window
    points = func.coalesce(ContributionEntry.points, 0)
    rows = db.execute(
        select(
            ContributionEntry.member_id,
            func.coalesce(func.sum(points).filter(ContributionEntry.earned_at > cutoff), 0),
            func.coalesce(func.sum(points), 0),
        )
        .where(ContributionEntry.member_id.in_(list(member_ids)))
        .group_by(ContributionEntry.member_id)
    ).all()
    return {m: (Decimal(a), Decimal(t)) for m, a, t in rows}
