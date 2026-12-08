"""Tracker requests, as members and managers see them (docs/scope/request-sources.md).

The worker matches requests and marks the ones a release covers
(enc0re.matching.requests); this module lists them. One definition of "open":
the tracker says `open`, nothing withdrew or dismissed it, and Enc0re found no
release for it (`is_open()` / `open_sql()`). A request with no title yet is open
too (the Requests page lists it); only matched ones have a unit to badge. Requests never
touch claims.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session

from enc0re.matching.match import REASONS
from enc0re.matching.requests import REASONS_MATCHED
from enc0re.models import (
    CatalogTitle,
    Claim,
    ReleaseSource,
    TrackerRequest,
    User,
)
from enc0re.variants import Profile, current_profile

Q = TrackerRequest

State = Literal["open", "pending", "filled"]

# For raw SQL on the table aliased `alias`.
OPEN_SQL_PARTS = (
    "{a}.status = 'open'",
    "{a}.match_status <> 'dismissed'",
    "{a}.withdrawn_at IS NULL",
    "{a}.fulfilled_release_id IS NULL",
)


def open_sql(alias: str) -> str:
    return " AND ".join(p.format(a=alias) for p in OPEN_SQL_PARTS)


def is_open(q=Q):
    """SQL condition: `q` (the model or an alias) is an open request."""
    return and_(
        q.status == "open",
        q.match_status != "dismissed",
        q.withdrawn_at.is_(None),
        q.fulfilled_release_id.is_(None),
    )


def listed(q=Q):
    """Requests members see: not withdrawn, not dismissed."""
    return and_(q.withdrawn_at.is_(None), q.match_status != "dismissed")


def any_requests(db: Session) -> bool:
    """Whether any source has sent a request: the nav link shows then."""
    return bool(db.scalar(select(exists().where(listed()))))


def request_sources(db: Session) -> list[tuple[str, str]]:
    """(name, label) of the sources that have listed requests, for the filter."""
    return [
        (r.name, r.label)
        for r in db.execute(
            select(ReleaseSource.name, ReleaseSource.label)
            .where(exists().where(Q.source_id == ReleaseSource.id, listed()))
            .order_by(ReleaseSource.label)
        )
    ]


def open_count(db: Session) -> int:
    return db.scalar(select(func.count()).where(is_open())) or 0


@dataclass
class RequestRow:
    id: int
    source: str
    source_label: str
    source_item_id: str
    name: str
    url: str | None
    requested_at: datetime
    # What members see: the tracker's status, or `filled` once Enc0re found a release.
    state: State
    # Enc0re found a release for it (whatever the tracker says).
    fulfilled: bool
    claimed_on_tracker: bool | None
    reward_amount: Decimal | None
    reward_unit: str | None
    # `matched` (the unit below is set), or `unresolved` / `pending`: no title yet.
    match_status: str
    match_reason: str | None
    message: str | None
    media_type: str | None
    tmdb_id: int | None
    title: str | None
    season_number: int | None
    episode_number: int | None
    # None: any variant of the title or season.
    variant_key: str | None
    variant_label: str | None
    # An active claim on the request's unit (its variant, if it has one).
    claimed_by: str | None


@dataclass
class RequestFilter:
    state: State | None = None
    source: str | None = None  # source name (slug)
    media_type: str | None = None
    # One unit, for the title page.
    title: tuple[str, int] | None = None
    # Managers' queue.
    unresolved: bool = False
    # One request by id, whatever its state (a manager's answer returns it).
    id: int | None = None


def _state(q: TrackerRequest, fulfilled: bool) -> State:
    if q.status == "filled":
        return "filled"
    if q.status == "pending":
        return "pending"
    return "filled" if fulfilled else "open"


def _message(q: TrackerRequest) -> str | None:
    if not q.match_reason:
        return None
    text = REASONS.get(q.match_reason) or REASONS_MATCHED.get(q.match_reason)
    return f"{text} {q.match_detail}" if text and q.match_detail else text


def _conditions(f: RequestFilter) -> list:
    conds = [Q.id == f.id] if f.id is not None else [listed()]
    if f.unresolved:
        conds.append(Q.match_status == "unresolved")
    if f.source:
        conds.append(ReleaseSource.name == f.source)
    if f.media_type:
        conds.append(Q.media_type == f.media_type)
    if f.title:
        conds.append(Q.media_type == f.title[0])
        conds.append(Q.tmdb_id == f.title[1])
        conds.append(Q.match_status == "matched")
    if f.state == "open":
        conds.append(is_open())
    elif f.state == "pending":
        conds.append(Q.status == "pending")
    elif f.state == "filled":
        conds.append(
            or_(Q.status == "filled", and_(Q.status == "open", Q.fulfilled_release_id.is_not(None)))
        )
    return conds


def request_review_summary(db: Session) -> tuple[int, datetime | None]:
    count, oldest = db.execute(
        select(func.count(), func.min(Q.ingested_at)).where(
            *_conditions(RequestFilter(unresolved=True))
        )
    ).one()
    return count, oldest


def _claimer():
    """The username of an active claim on the request's unit (its variant, if any)."""
    return (
        select(User.username)
        .join(Claim, Claim.member_id == User.id)
        .where(
            Claim.state == "active",
            Claim.media_type == Q.media_type,
            Claim.tmdb_id == Q.tmdb_id,
            Claim.season_number.is_not_distinct_from(Q.season_number),
            or_(Q.variant_key.is_(None), Claim.variant_key == Q.variant_key),
        )
        .order_by(Claim.created_at)
        .limit(1)
        .correlate(Q)
        .scalar_subquery()
    )


def list_requests(
    db: Session,
    f: RequestFilter | None = None,
    *,
    page: int = 1,
    page_size: int = 50,
    profile: Profile | None = None,
) -> tuple[int, list[RequestRow]]:
    """(total, one page): open first, then pending, then filled; open ones by
    reward (highest first, none last), then oldest."""
    f = f or RequestFilter()
    profile = profile or current_profile(db)
    conds = _conditions(f)
    base = select(Q).join(ReleaseSource, ReleaseSource.id == Q.source_id).where(*conds)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rank = case(
        (is_open(), 0),
        (Q.status == "pending", 1),
        else_=2,
    )
    rows = db.execute(
        select(
            Q,
            ReleaseSource.name,
            ReleaseSource.label,
            CatalogTitle.title,
            _claimer().label("claimed_by"),
        )
        .join(ReleaseSource, ReleaseSource.id == Q.source_id)
        .outerjoin(
            CatalogTitle,
            and_(CatalogTitle.media_type == Q.media_type, CatalogTitle.tmdb_id == Q.tmdb_id),
        )
        .where(*conds)
        .order_by(rank, Q.reward_amount.desc().nulls_last(), Q.requested_at, Q.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return total, [
        RequestRow(
            id=q.id,
            source=name,
            source_label=label,
            source_item_id=q.source_item_id,
            name=q.name,
            url=q.url,
            requested_at=q.requested_at,
            state=_state(q, q.fulfilled_release_id is not None),
            fulfilled=q.fulfilled_release_id is not None,
            claimed_on_tracker=q.claimed_on_tracker,
            reward_amount=q.reward_amount,
            reward_unit=q.reward_unit,
            match_status=q.match_status,
            match_reason=q.match_reason,
            message=_message(q),
            media_type=q.media_type,
            tmdb_id=q.tmdb_id,
            title=title,
            season_number=q.season_number,
            episode_number=q.episode_number,
            variant_key=q.variant_key,
            variant_label=profile.label_or_key(q.variant_key) if q.variant_key else None,
            claimed_by=claimer if q.match_status == "matched" else None,
        )
        for q, name, label, title, claimer in rows
    ]


@dataclass
class OpenRequest:
    source_label: str
    url: str | None
    reward_amount: Decimal | None
    reward_unit: str | None


def open_for_work(
    db: Session, media_type: str, tmdb_id: int, season_number: int | None, variant_key: str
) -> list[OpenRequest]:
    """Open requests a claim of this work (and variant) would answer: the
    claim form's "Requested on …". Highest reward first."""
    rows = db.execute(
        select(ReleaseSource.label, Q.url, Q.reward_amount, Q.reward_unit)
        .join(ReleaseSource, ReleaseSource.id == Q.source_id)
        .where(
            is_open(),
            Q.media_type == media_type,
            Q.tmdb_id == tmdb_id,
            Q.season_number.is_not_distinct_from(season_number),
            or_(Q.variant_key.is_(None), Q.variant_key == variant_key),
        )
        .order_by(Q.reward_amount.desc().nulls_last(), Q.requested_at, Q.id)
    ).all()
    return [OpenRequest(*r) for r in rows]
