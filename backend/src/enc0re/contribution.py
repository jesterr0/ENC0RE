"""Contribution module: points for completed claims (docs/reference/decisions/0004-contribution.md).

Off by default (`contribution.enabled`). When on, completing a claim writes one
ledger entry in the completion's transaction (`award`, called by
`enc0re.matching.complete.complete_claim`); the unique claim_id makes a
replayed or racing completion award nothing extra.

Points are valued by the first matching rule (`contribution.rules`): per movie,
or per episode for a season, with the episode count taken from the catalog at
completion. A season without a count gets an entry with no points ("needs
value") for a manager to set.

Active points are the entries earned within the window, summed at read time;
all-time points never fall off. Status, against the member's minimum (the
lowest minimum among their member labels, else the site-wide one; a member with
an exempt label is always on track):
`on_track`, `at_risk` (on track now, below once what falls off within the
warning days is gone), `below`, or `new` (would be at risk or below, but joined
within the grace days). The worker stores each member's status
(`refresh_standings`) so a change shows the member one notice.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Integer, case, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from enc0re.models import (
    CatalogSeason,
    Claim,
    ContributionEntry,
    ContributionStanding,
    MemberLabel,
    MemberLabelAssignment,
    User,
)
from enc0re.settings import get_setting

SLUG = r"^[a-z0-9][a-z0-9-]{0,31}$"
STATUS_ORDER = {"below": 0, "at_risk": 1, "new": 2, "on_track": 3}


class ContributionError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


# ---------------------------------------------------------------- rules


class Rule(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    # Variant attribute (or qualifier) values the claim's key must contain, e.g.
    # {"res": "2160p"}. Empty matches every claim.
    match: dict[str, str] = Field(default_factory=dict, max_length=8)
    # Points per movie / per episode of a season. None: the rule doesn't value
    # that scope, so the next rule is tried.
    movie: float | None = Field(default=None, ge=0, le=1000)
    episode: float | None = Field(default=None, ge=0, le=1000)

    @model_validator(mode="after")
    def _check(self) -> Rule:
        for k, v in self.match.items():
            if not re.match(SLUG, k) or not re.match(SLUG, v):
                raise ValueError("rule matches use variant keys and values (lowercase slugs)")
        if self.movie is None and self.episode is None:
            raise ValueError(f"rule {self.label!r} values nothing")
        return self

    def fits(self, variant_key: str) -> bool:
        pairs = set(variant_key.split("|"))
        return all(f"{k}={v}" in pairs for k, v in self.match.items())


class Rules(BaseModel):
    rules: list[Rule] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def _check(self) -> Rules:
        last = self.rules[-1]
        if last.match or last.movie is None or last.episode is None:
            raise ValueError(
                "the last rule is the default: it matches everything and values movies and episodes"
            )
        return self


def current_rules(db: Session) -> list[Rule]:
    return Rules(rules=get_setting(db, "contribution.rules")).rules


def enabled(db: Session) -> bool:
    return bool(get_setting(db, "contribution.enabled"))


@dataclass
class Value:
    points: Decimal | None
    episodes: int | None
    rule: str


def episode_count(db: Session, tmdb_id: int, season_number: int) -> int | None:
    return db.scalar(
        select(CatalogSeason.episode_count).where(
            CatalogSeason.series_id == tmdb_id, CatalogSeason.season_number == season_number
        )
    )


def value_of(
    db: Session,
    media_type: str,
    tmdb_id: int,
    season_number: int | None,
    variant_key: str,
    *,
    rules: list[Rule] | None = None,
    round_up: bool | None = None,
) -> Value:
    rules = rules if rules is not None else current_rules(db)
    if round_up is None:
        round_up = bool(get_setting(db, "contribution.round_up_seasons"))
    movie = media_type == "movie"
    rule = next(
        r for r in rules if r.fits(variant_key) and (r.movie if movie else r.episode) is not None
    )
    if movie:
        return Value(Decimal(str(rule.movie)), None, rule.label)
    episodes = episode_count(db, tmdb_id, season_number) if season_number is not None else None
    if not episodes:
        return Value(None, None, rule.label)
    total = rule.episode * episodes
    if round_up:
        total = math.ceil(total)
    return Value(Decimal(str(round(total, 2))), episodes, rule.label)


# ---------------------------------------------------------------- writing entries


def _claim_entry_values(db: Session, claim: Claim, earned_at: datetime, **kw) -> dict[str, Any]:
    v = value_of(db, claim.media_type, claim.tmdb_id, claim.season_number, claim.variant_key, **kw)
    return {
        "member_id": claim.member_id,
        "kind": "claim",
        "claim_id": claim.id,
        "points": v.points,
        "episodes": v.episodes,
        "rule": v.rule,
        "earned_at": earned_at,
    }


def award(db: Session, claim: Claim) -> bool:
    """The completed claim's entry, in the caller's transaction. False when the
    module is off or the claim already has one."""
    if not enabled(db):
        return False
    row = _claim_entry_values(db, claim, claim.closed_at or datetime.now(UTC))
    result = db.execute(
        insert(ContributionEntry)
        .values(**row)
        .on_conflict_do_nothing(index_elements=["claim_id"])
        .returning(ContributionEntry.id)
    )
    return result.scalar() is not None


def backfill(db: Session) -> int:
    """Entries for completed claims that have none, under the current rules."""
    rules = current_rules(db)
    round_up = bool(get_setting(db, "contribution.round_up_seasons"))
    claims = db.scalars(
        select(Claim)
        .outerjoin(ContributionEntry, ContributionEntry.claim_id == Claim.id)
        .where(Claim.state == "completed", ContributionEntry.id.is_(None))
        .order_by(Claim.id)
    ).all()
    created = 0
    for claim in claims:
        row = _claim_entry_values(
            db, claim, claim.closed_at or claim.created_at, rules=rules, round_up=round_up
        )
        result = db.execute(
            insert(ContributionEntry)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["claim_id"])
            .returning(ContributionEntry.id)
        )
        created += result.scalar() is not None
    return created


def recompute_member(db: Session, member_id: int) -> int:
    """Value the member's claim entries again under the current rules. An entry
    the rules still can't value keeps the points a manager set."""
    rules = current_rules(db)
    round_up = bool(get_setting(db, "contribution.round_up_seasons"))
    rows = db.execute(
        select(ContributionEntry, Claim)
        .join(Claim, Claim.id == ContributionEntry.claim_id)
        .where(ContributionEntry.member_id == member_id)
        .with_for_update(of=ContributionEntry)
    ).all()
    changed = 0
    for entry, claim in rows:
        v = value_of(
            db,
            claim.media_type,
            claim.tmdb_id,
            claim.season_number,
            claim.variant_key,
            rules=rules,
            round_up=round_up,
        )
        points = v.points if v.points is not None else entry.points
        if (points, v.episodes, v.rule) != (entry.points, entry.episodes, entry.rule):
            entry.points, entry.episodes, entry.rule = points, v.episodes, v.rule
            entry.updated_at = func.now()
            changed += 1
    db.flush()
    return changed


def adjust(
    db: Session,
    member_id: int,
    points: float | Decimal,
    reason: str,
    actor: User | None,
    earned_at: datetime | None = None,
    category: str | None = None,
) -> ContributionEntry:
    """Add an adjustment, earned now or on an earlier date (`earned_at`).

    A backdated adjustment falls off at `earned_at + window` like any entry, so
    one older than the window counts toward all-time points only. `actor` is
    None for the server operator (`enc0re import-contribution`).
    """
    now = datetime.now(UTC)
    if earned_at is not None and earned_at > now:
        raise ContributionError(422, "future_date", "An adjustment can't be earned in the future.")
    entry = ContributionEntry(
        member_id=member_id,
        kind="adjustment",
        points=Decimal(str(points)),
        earned_at=earned_at or now,
        reason=reason,
        category=category,
        actor_id=actor.id if actor else None,
    )
    db.add(entry)
    db.flush()
    return entry


def set_value(
    db: Session, entry_id: int, points: float, reason: str, actor: User
) -> ContributionEntry:
    entry = db.get(ContributionEntry, entry_id, with_for_update=True)
    if entry is None or entry.kind != "claim":
        raise ContributionError(404, "not_found", "No such claim entry.")
    entry.points = Decimal(str(points))
    entry.reason = reason
    entry.actor_id = actor.id
    entry.updated_at = func.now()
    db.flush()
    return entry


# ---------------------------------------------------------------- standing


@dataclass
class Settings:
    window: timedelta
    warning: timedelta
    grace: timedelta
    minimum: float | None

    @classmethod
    def load(cls, db: Session) -> Settings:
        return cls(
            window=timedelta(days=get_setting(db, "contribution.window_days")),
            warning=timedelta(days=get_setting(db, "contribution.warning_days")),
            grace=timedelta(days=get_setting(db, "contribution.grace_days")),
            minimum=get_setting(db, "contribution.minimum"),
        )


@dataclass
class Summary:
    member_id: int
    username: str
    joined_at: datetime
    active: float
    all_time: float
    # Active points that fall off within the warning days.
    falling: float
    last_completion: datetime | None
    needs_value: int
    status: str = "on_track"
    # The member's own minimum (a label's override, else the site-wide one).
    minimum: float | None = None
    # An exempt label: always on track.
    exempt: bool = False


def member_minimum(site: float | None, label_min: float | None) -> float | None:
    """The lowest override among the member's labels wins; with none, the site's."""
    return label_min if label_min is not None else site


def status_of(
    active: float,
    falling: float,
    joined_at: datetime,
    minimum: float | None,
    grace: timedelta,
    now: datetime,
    *,
    exempt: bool = False,
) -> str:
    if exempt or minimum is None:
        return "on_track"
    if active >= minimum and active - falling >= minimum:
        return "on_track"
    if joined_at > now - grace:
        return "new"
    return "below" if active < minimum else "at_risk"


def summaries(
    db: Session, *, member_id: int | None = None, now: datetime | None = None
) -> list[Summary]:
    """Every active member's points and status (or one member's), in one query.

    An entry is active while `earned_at > now - window`, so it falls off at
    `earned_at + window`; it falls off within the warning days when that is at
    or before `now + warning`.
    """
    now = now or datetime.now(UTC)
    s = Settings.load(db)
    cutoff = now - s.window
    warn_cutoff = now - s.window + s.warning
    e = ContributionEntry
    pts = func.coalesce(e.points, 0)
    active = e.earned_at > cutoff
    # Each member's label overrides (hidden labels count too: managers set them).
    lab = (
        select(
            MemberLabelAssignment.user_id,
            func.min(MemberLabel.min_points).label("min_points"),
            func.bool_or(MemberLabel.exempt).label("exempt"),
        )
        .join(MemberLabel, MemberLabel.id == MemberLabelAssignment.label_id)
        .group_by(MemberLabelAssignment.user_id)
        .subquery()
    )
    q = (
        select(
            User.id,
            User.username,
            User.created_at,
            func.coalesce(func.sum(case((active, pts), else_=literal(0))), 0),
            func.coalesce(func.sum(pts), 0),
            func.coalesce(
                func.sum(case((active & (e.earned_at <= warn_cutoff), pts), else_=literal(0))), 0
            ),
            func.max(case((e.kind == "claim", e.earned_at))),
            func.count(e.id).filter(e.kind == "claim", e.points.is_(None)).cast(Integer),
            lab.c.min_points,
            func.coalesce(lab.c.exempt, False),
        )
        .outerjoin(e, e.member_id == User.id)
        .outerjoin(lab, lab.c.user_id == User.id)
        .where(User.is_active.is_(True))
        .group_by(User.id, lab.c.min_points, lab.c.exempt)
        .order_by(func.lower(User.username))
    )
    if member_id is not None:
        q = q.where(User.id == member_id)
    out = []
    for mid, name, joined, act, total, falling, last, needs, label_min, exempt in db.execute(q):
        summary = Summary(
            mid, name, joined, float(act), float(total), float(falling), last, needs or 0
        )
        summary.exempt = bool(exempt)
        if not summary.exempt:
            summary.minimum = member_minimum(
                s.minimum, float(label_min) if label_min is not None else None
            )
        summary.status = status_of(
            summary.active,
            summary.falling,
            joined,
            summary.minimum,
            s.grace,
            now,
            exempt=summary.exempt,
        )
        out.append(summary)
    return out


@dataclass
class StandingChange:
    member_id: int
    old: str | None
    new: str


def refresh_standings(db: Session, now: datetime | None = None) -> list[StandingChange]:
    """Store each member's status; a change resets their notice. Run by the worker."""
    if not enabled(db):
        return []
    now = now or datetime.now(UTC)
    stored = dict(
        db.execute(select(ContributionStanding.member_id, ContributionStanding.status)).all()
    )
    changes = []
    for summary in summaries(db, now=now):
        old = stored.get(summary.member_id)
        if old == summary.status:
            continue
        changes.append(StandingChange(summary.member_id, old, summary.status))
        stmt = insert(ContributionStanding).values(
            member_id=summary.member_id, status=summary.status, since=now, notice_dismissed=False
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=[ContributionStanding.member_id],
                set_={"status": summary.status, "since": now, "notice_dismissed": False},
            )
        )
    return changes


def notice(db: Session, member_id: int) -> ContributionStanding | None:
    """The member's undismissed notice: their stored status is at risk or below."""
    return db.scalar(
        select(ContributionStanding).where(
            ContributionStanding.member_id == member_id,
            ContributionStanding.status.in_(("at_risk", "below")),
            ContributionStanding.notice_dismissed.is_(False),
        )
    )


def dismiss_notice(db: Session, member_id: int) -> None:
    db.execute(
        update(ContributionStanding)
        .where(ContributionStanding.member_id == member_id)
        .values(notice_dismissed=True)
    )


# ---------------------------------------------------------------- one member's detail


@dataclass
class EntryView:
    entry: ContributionEntry
    claim: Claim | None
    falls_off_at: datetime
    active: bool


@dataclass
class PendingView:
    claim: Claim
    value: Value


@dataclass
class MemberView:
    summary: Summary
    entries: list[EntryView] = field(default_factory=list)
    pending: list[PendingView] = field(default_factory=list)


def member_view(
    db: Session, member_id: int, *, include_old: bool = False, now: datetime | None = None
) -> MemberView | None:
    """Points, status, entries (active ones and those needing a value; every
    one with include_old) and the active claims' pending value."""
    now = now or datetime.now(UTC)
    found = summaries(db, member_id=member_id, now=now)
    if not found:
        return None
    window = Settings.load(db).window
    view = MemberView(found[0])
    conds = [ContributionEntry.member_id == member_id]
    if not include_old:
        conds.append(
            (ContributionEntry.earned_at > now - window) | ContributionEntry.points.is_(None)
        )
    for entry, claim in db.execute(
        select(ContributionEntry, Claim)
        .outerjoin(Claim, Claim.id == ContributionEntry.claim_id)
        .where(*conds)
        .order_by(ContributionEntry.earned_at.desc(), ContributionEntry.id.desc())
    ):
        falls = entry.earned_at + window
        view.entries.append(EntryView(entry, claim, falls, falls > now))
    rules = current_rules(db)
    round_up = bool(get_setting(db, "contribution.round_up_seasons"))
    for claim in db.scalars(
        select(Claim)
        .where(Claim.member_id == member_id, Claim.state == "active")
        .order_by(Claim.created_at)
    ):
        v = value_of(
            db,
            claim.media_type,
            claim.tmdb_id,
            claim.season_number,
            claim.variant_key,
            rules=rules,
            round_up=round_up,
        )
        view.pending.append(PendingView(claim, v))
    return view
