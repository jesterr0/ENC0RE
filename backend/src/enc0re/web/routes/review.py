"""Operator review (manager): sightings, manual completion, and event deliveries."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Boolean, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from enc0re import activity
from enc0re.claiming import ClaimError, _locked_claim, _require_active, describe_claim, notify_owner
from enc0re.events import CONSUMER_ERROR, DELIVERY_ERROR, enabled_names, retry_delivery
from enc0re.matching.apply import process_sighting
from enc0re.matching.complete import complete_claim
from enc0re.matching.match import REASONS
from enc0re.models import (
    CatalogTitle,
    Claim,
    Consumer,
    OutboxDelivery,
    OutboxEvent,
    Release,
    ReleaseSource,
    Sighting,
    User,
)
from enc0re.settings import get_setting
from enc0re.variants import current_profile
from enc0re.web.deps import Db, Manager, require_admin

router = APIRouter(tags=["review"])

SightingStatus = Literal["pending", "matched", "unresolved", "ignored", "dismissed"]


class ClaimRef(BaseModel):
    id: int
    title: str
    member: str
    state: str
    season_number: int | None
    variant_key: str


class SightingOut(BaseModel):
    id: int
    source: str
    source_label: str
    source_mode: str
    source_item_id: str
    raw_name: str
    url: str | None
    published_at: datetime
    ingested_at: datetime
    updated_at: datetime
    status: SightingStatus
    reason: str | None
    message: str | None
    detail: str | None
    evidence: dict[str, Any]
    external_ids: dict[str, Any]
    parsed: dict[str, Any] | None
    release_id: int | None
    release_name: str | None
    claim: ClaimRef | None
    # The manager who confirmed a sighting from a review-mode source.
    confirmed_by: str | None
    confirmed_at: datetime | None
    # A manager's resolution, applied over the name, the adapter's evidence and
    # the external IDs: {"attributes": {key: value | None}, "title":
    # {"media_type", "tmdb_id"}, "season": n}, each key optional.
    resolved: dict[str, Any] | None = None
    resolved_by: str | None = None
    attempts: int
    last_error: str | None
    # Its source withdrew the item (docs/scope/withdrawn-sightings.md).
    withdrawn_at: datetime | None = None


class ReasonCount(BaseModel):
    code: str
    label: str
    count: int


class SightingPage(BaseModel):
    items: list[SightingOut]
    total: int
    page: int
    page_size: int
    # Unresolved count over all sources, for the navigation badge.
    unresolved: int
    # Reasons under the status, source and text filters (not the reason
    # filter), most common first: the reason picker and bulk actions.
    reasons: list[ReasonCount] = []


def _sightings_out(db: Db, rows) -> list[SightingOut]:
    claim_ids = {s.claim_id for s, *_ in rows if s.claim_id}
    claims = {
        c.id: ClaimRef(
            id=c.id,
            title=c.title_snapshot,
            member=name,
            state=c.state,
            season_number=c.season_number,
            variant_key=c.variant_key,
        )
        for c, name in db.execute(
            select(Claim, User.username)
            .join(User, User.id == Claim.member_id)
            .where(Claim.id.in_(claim_ids))
        )
    }
    people = {s.confirmed_by for s, *_ in rows if s.confirmed_by} | {
        s.resolved_evidence["by"]
        for s, *_ in rows
        if s.resolved_evidence and s.resolved_evidence.get("by")
    }
    confirmers = {u.id: u.username for u in db.scalars(select(User).where(User.id.in_(people)))}
    out = []
    for s, src, release_name in rows:
        out.append(
            SightingOut(
                id=s.id,
                source=src.name,
                source_label=src.label,
                source_mode=src.mode,
                source_item_id=s.source_item_id,
                raw_name=s.raw_name,
                url=s.url,
                published_at=s.published_at,
                ingested_at=s.ingested_at,
                updated_at=s.updated_at,
                status=s.match_status,
                reason=s.match_reason,
                message=REASONS.get(s.match_reason) if s.match_reason else None,
                detail=s.match_detail,
                evidence=s.evidence,
                external_ids=s.external_ids,
                parsed=s.parsed,
                release_id=s.release_id,
                release_name=release_name,
                claim=claims.get(s.claim_id),
                confirmed_by=confirmers.get(s.confirmed_by),
                confirmed_at=s.confirmed_at,
                resolved=_public_resolution(s.resolved_evidence),
                resolved_by=confirmers.get((s.resolved_evidence or {}).get("by")),
                attempts=s.attempts,
                last_error=s.last_error,
                withdrawn_at=s.withdrawn_at,
            )
        )
    return out


# What a resolution says about the release; "by" and "confirms" are bookkeeping.
RESOLUTION_KEYS = ("attributes", "title", "season")


def _public_resolution(resolved: dict[str, Any] | None) -> dict[str, Any] | None:
    if not resolved:
        return None
    return {k: resolved[k] for k in RESOLUTION_KEYS if k in resolved}


def _sighting_query():
    return (
        select(Sighting, ReleaseSource, Release.name)
        .join(ReleaseSource, ReleaseSource.id == Sighting.source_id)
        .outerjoin(Release, Release.id == Sighting.release_id)
    )


def _filters(status_: str, source_id: int | None, q: str | None, reason: str | None = None) -> list:
    where = []
    if status_ != "all":
        where.append(Sighting.match_status == status_)
    if source_id is not None:
        where.append(Sighting.source_id == source_id)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append(Sighting.raw_name.ilike(f"%{escaped}%", escape="\\"))
    if reason:
        where.append(Sighting.match_reason == reason)
    return where


@router.get("/sightings", response_model=SightingPage)
def list_sightings(
    db: Db,
    _manager: Manager,
    status_: SightingStatus | Literal["all"] = Query(default="unresolved", alias="status"),
    source_id: int | None = None,
    q: str | None = Query(default=None, max_length=100),
    reason: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> SightingPage:
    where = _filters(status_, source_id, q, reason)
    total = db.scalar(select(func.count()).select_from(Sighting).where(*where))
    rows = db.execute(
        _sighting_query()
        .where(*where)
        .order_by(Sighting.updated_at.desc(), Sighting.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    unresolved = db.scalar(
        select(func.count()).select_from(Sighting).where(Sighting.match_status == "unresolved")
    )
    reasons = [
        ReasonCount(code=code, label=REASONS.get(code, code), count=n)
        for code, n in db.execute(
            select(Sighting.match_reason, func.count())
            .where(*_filters(status_, source_id, q))
            .group_by(Sighting.match_reason)
            .order_by(func.count().desc(), Sighting.match_reason)
        )
        if code
    ]
    return SightingPage(
        items=_sightings_out(db, rows),
        total=total,
        page=page,
        page_size=page_size,
        unresolved=unresolved,
        reasons=reasons,
    )


def _sighting(db: Db, sighting_id: int) -> SightingOut:
    rows = db.execute(_sighting_query().where(Sighting.id == sighting_id)).all()
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sighting.")
    return _sightings_out(db, rows)[0]


def _locked_sighting(db: Db, sighting_id: int) -> Sighting:
    s = db.scalar(select(Sighting).where(Sighting.id == sighting_id).with_for_update())
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sighting.")
    return s


def _not_withdrawn(s: Sighting) -> None:
    if s.withdrawn_at is not None:
        raise ClaimError(
            409, "withdrawn", "Its source withdrew this item; it comes back if the source sends it."
        )


class DismissIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("/sightings/{sighting_id}/dismiss", response_model=SightingOut)
def dismiss(sighting_id: int, body: DismissIn, db: Db, manager: Manager) -> SightingOut:
    s = _locked_sighting(db, sighting_id)
    if s.match_reason == "completed":
        raise ClaimError(409, "completed", "This sighting completed a claim.")
    s.match_status = "dismissed"
    note = (body.reason or "").strip()
    s.match_detail = f"Dismissed by {manager.username}" + (f": {note}" if note else ".")
    activity.record(
        db, manager, "sighting.dismissed", ("sighting", s.id, s.raw_name), reason=note or None
    )
    db.commit()
    return _sighting(db, sighting_id)


@router.post("/sightings/{sighting_id}/rematch", response_model=SightingOut)
def rematch(sighting_id: int, db: Db, manager: Manager) -> SightingOut:
    """Queue the sighting for matching again (the worker picks it up)."""
    s = _locked_sighting(db, sighting_id)
    if s.match_reason == "completed":
        raise ClaimError(409, "completed", "This sighting completed a claim.")
    _not_withdrawn(s)
    s.match_status = "pending"
    s.match_reason = s.match_detail = s.last_error = None
    s.attempts = 0
    s.next_attempt_at = None
    activity.record(db, manager, "sighting.rematched", ("sighting", s.id, s.raw_name))
    db.commit()
    return _sighting(db, sighting_id)


class ConfirmIn(BaseModel):
    updated_at: AwareDatetime


def _require_sighting_revision(sighting: Sighting, updated_at: datetime | None) -> None:
    if sighting.updated_at != updated_at:
        raise ClaimError(
            409, "sighting_changed", "The sighting changed. Reload it and review again."
        )


@router.post("/sightings/{sighting_id}/confirm", response_model=SightingOut)
def confirm(
    sighting_id: int, db: Db, manager: Manager, body: ConfirmIn | None = None
) -> SightingOut:
    """Vouch for a sighting (from a review-mode source), then match it again at once.

    It is matched as if its source were trusted: the release is recorded, and an
    active claim it fits completes (subject to the usual chronology rules).
    """
    s = _locked_sighting(db, sighting_id)
    if s.match_reason == "completed":
        raise ClaimError(409, "completed", "This sighting completed a claim.")
    _not_withdrawn(s)
    _require_sighting_revision(s, body.updated_at if body else None)
    if s.confirmed_at is None:
        s.confirmed_at = func.now()
        s.confirmed_by = manager.id
    s.match_status = "pending"
    s.match_reason = s.match_detail = s.last_error = None
    s.attempts = 0
    s.next_attempt_at = None
    db.flush()
    process_sighting(db, s.id)
    activity.record(db, manager, "sighting.confirmed", ("sighting", s.id, s.raw_name))
    db.commit()
    return _sighting(db, sighting_id)


class ResolvedTitle(BaseModel):
    media_type: Literal["movie", "tv"]
    tmdb_id: int = Field(ge=1)


class ResolveIn(BaseModel):
    updated_at: AwareDatetime
    # Profile attribute key -> value key; qualifier key -> value key or None (none).
    attributes: dict[str, str | None] = Field(default_factory=dict, max_length=16)
    # The title, when the IDs are missing, unknown or disagree.
    title: ResolvedTitle | None = None
    # The season, for a series whose name doesn't say it (or says another scope).
    season: int | None = Field(default=None, ge=0, le=1000)


def _resolution(db: Db, body: ResolveIn) -> dict[str, Any]:
    if not (body.attributes or body.title or body.season is not None):
        raise ClaimError(422, "empty", "Pick a variant, a title or a season.")
    definition = current_profile(db).definition
    attrs = {a.key: a for a in definition.attributes}
    quals = {q.key: q for q in definition.qualifiers}
    for key, value in body.attributes.items():
        owner = attrs.get(key) or quals.get(key)
        if owner is None:
            raise ClaimError(422, "unknown_attribute", f"The profile has no {key!r}.")
        if value is None:
            if key in attrs:
                raise ClaimError(422, "value_required", f"Pick a value for {owner.label}.")
            continue
        if value not in {v.key for v in owner.values}:
            raise ClaimError(422, "unknown_value", f"{owner.label} has no value {value!r}.")
    out: dict[str, Any] = {}
    if body.attributes:
        out["attributes"] = body.attributes
    if body.title:
        known = db.scalar(
            select(CatalogTitle.tmdb_id).where(
                CatalogTitle.media_type == body.title.media_type,
                CatalogTitle.tmdb_id == body.title.tmdb_id,
            )
        )
        if known is None:
            raise ClaimError(422, "unknown_title", "That title is not in the catalog.")
        if body.title.media_type == "movie" and body.season is not None:
            raise ClaimError(422, "movie_season", "A movie has no season.")
        out["title"] = body.title.model_dump()
    if body.season is not None:
        out["season"] = body.season
    return out


def _requeue(s: Sighting) -> None:
    s.match_status = "pending"
    s.match_reason = s.match_detail = s.last_error = None
    s.attempts = 0
    s.next_attempt_at = None


@router.post("/sightings/{sighting_id}/resolve", response_model=SightingOut)
def resolve(sighting_id: int, body: ResolveIn, db: Db, manager: Manager) -> SightingOut:
    """Say what the release is, where matching couldn't tell (its variant,
    title or season), then match it again at once.

    The answer is stored on the sighting and wins over the name, the adapter's
    evidence and the external IDs in every later match (a profile change,
    `enc0re reparse`), until the source changes the item. Resolving also
    confirms the sighting: it is matched as if its source were trusted.
    """
    s = _locked_sighting(db, sighting_id)
    if s.match_reason == "completed":
        raise ClaimError(409, "completed", "This sighting completed a claim.")
    _not_withdrawn(s)
    _require_sighting_revision(s, body.updated_at)
    if db.scalar(select(ReleaseSource.mode).where(ReleaseSource.id == s.source_id)) == "observe":
        raise ClaimError(
            409, "observe_source", "Its source only observes; its sightings never complete claims."
        )
    if s.match_status not in ("unresolved", "ignored"):
        raise ClaimError(409, "not_in_review", "Only a sighting in review can be resolved.")
    resolution = _resolution(db, body)
    previous = s.resolved_evidence or {}
    # Whether this resolution brought the confirmation (cleared with it), or
    # the sighting was confirmed before (kept).
    resolution["confirms"] = bool(previous.get("confirms")) or s.confirmed_at is None
    resolution["by"] = manager.id
    s.resolved_evidence = resolution
    if s.confirmed_at is None:
        s.confirmed_at = func.now()
        s.confirmed_by = manager.id
    _requeue(s)
    db.flush()
    process_sighting(db, s.id)
    activity.record(db, manager, "sighting.resolved", ("sighting", s.id, s.raw_name))
    db.commit()
    return _sighting(db, sighting_id)


@router.delete("/sightings/{sighting_id}/resolve", response_model=SightingOut)
def clear_resolution(
    sighting_id: int, db: Db, manager: Manager, updated_at: AwareDatetime = Query()
) -> SightingOut:
    """Forget a resolution (and the confirmation it brought; one made before
    stays), then match the sighting again at once as its source sent it."""
    s = _locked_sighting(db, sighting_id)
    if s.match_reason == "completed":
        raise ClaimError(409, "completed", "This sighting completed a claim.")
    _not_withdrawn(s)
    _require_sighting_revision(s, updated_at)
    if s.resolved_evidence is None:
        raise ClaimError(409, "not_resolved", "This sighting has no resolution.")
    if s.resolved_evidence.get("confirms"):
        s.confirmed_at = s.confirmed_by = None
    s.resolved_evidence = None
    _requeue(s)
    db.flush()
    process_sighting(db, s.id)
    activity.record(db, manager, "sighting.resolution_cleared", ("sighting", s.id, s.raw_name))
    db.commit()
    return _sighting(db, sighting_id)


class BulkIn(BaseModel):
    """One action on every sighting the filters select (the review list's filters)."""

    action: Literal["dismiss", "rematch", "resolve"]
    status: SightingStatus | Literal["all"] = "unresolved"
    source_id: int | None = None
    q: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=64)
    # dismiss: the note shown on each sighting.
    note: str | None = Field(default=None, max_length=500)
    # resolve: profile attribute/qualifier -> value, as in a single resolution.
    attributes: dict[str, str | None] = Field(default_factory=dict, max_length=16)
    # True: count what the action would touch and change nothing.
    dry_run: bool = False
    # The count from the dry run: the action is refused if it changed since.
    expected: int | None = Field(default=None, ge=0)


class BulkOut(BaseModel):
    count: int


def _bulk_where(db: Db, body: BulkIn) -> list:
    where = _filters(body.status, body.source_id, body.q, body.reason)
    # A sighting that completed a claim is never reopened or dismissed.
    where.append(or_(Sighting.match_reason.is_(None), Sighting.match_reason != "completed"))
    if body.action == "dismiss":
        where.append(Sighting.match_status.in_(("unresolved", "ignored", "matched")))
    else:
        where.append(Sighting.withdrawn_at.is_(None))
    if body.action == "rematch":
        where.append(Sighting.match_status != "pending")
    if body.action == "resolve":
        where.append(Sighting.match_status.in_(("unresolved", "ignored")))
        observing = select(ReleaseSource.id).where(ReleaseSource.mode == "observe")
        where.append(Sighting.source_id.not_in(observing))
    return where


BULK_ACTIVITY = {
    "dismiss": "sighting.bulk_dismissed",
    "rematch": "sighting.bulk_rematched",
    "resolve": "sighting.bulk_resolved",
}

REQUEUED = {
    "match_status": "pending",
    "match_reason": None,
    "match_detail": None,
    "last_error": None,
    "attempts": 0,
    "next_attempt_at": None,
}


@router.post("/sightings/bulk", response_model=BulkOut)
def bulk(body: BulkIn, db: Db, manager: Manager) -> BulkOut:
    """Dismiss, match again or resolve every sighting the filters select.

    Send `dry_run` first and show the count; the real call sends it back as
    `expected` and is refused if the selection changed in between. Rematched
    and resolved sightings are matched by the worker (not here), and a sighting
    that comes back to review for the same reason sends no new alert.
    """
    resolution = (
        _resolution(db, ResolveIn(updated_at=datetime.now(UTC), attributes=body.attributes))
        if body.action == "resolve"
        else None
    )
    if resolution is not None and set(resolution) != {"attributes"}:
        raise ClaimError(422, "empty", "Pick the variant to resolve them to.")
    where = _bulk_where(db, body)
    count = db.scalar(select(func.count()).select_from(Sighting).where(*where)) or 0
    if body.dry_run:
        return BulkOut(count=count)
    if body.expected is None or body.expected != count:
        raise ClaimError(
            409, "selection_changed", f"The selection changed ({count} now). Check it again."
        )
    if count == 0:
        return BulkOut(count=0)
    if body.action == "dismiss":
        note = (body.note or "").strip()
        values: dict[str, Any] = {
            "match_status": "dismissed",
            "match_detail": f"Dismissed by {manager.username}" + (f": {note}" if note else "."),
        }
    elif body.action == "rematch":
        values = dict(REQUEUED)
    else:
        old = Sighting.resolved_evidence
        attrs = func.coalesce(old["attributes"], cast({}, JSONB)).op("||")(
            cast(resolution["attributes"], JSONB)
        )
        # As a single resolution: keep any title or season, merge the attributes;
        # the resolution brought the confirmation unless one was there before.
        confirms = or_(
            func.coalesce(old["confirms"].astext.cast(Boolean), False),
            Sighting.confirmed_at.is_(None),
        )
        values = {
            **REQUEUED,
            "resolved_evidence": func.coalesce(old, cast({}, JSONB)).op("||")(
                func.jsonb_build_object("attributes", attrs, "by", manager.id, "confirms", confirms)
            ),
            "confirmed_at": func.coalesce(Sighting.confirmed_at, func.now()),
            "confirmed_by": func.coalesce(Sighting.confirmed_by, manager.id),
        }
    db.execute(
        update(Sighting).where(*where).values(**values),
        execution_options={"synchronize_session": False},
    )
    activity.record(
        db,
        manager,
        BULK_ACTIVITY[body.action],
        ("site", None, f"{count} sightings"),
        count=count,
        filters={
            k: v
            for k, v in body.model_dump(include={"status", "source_id", "q", "reason"}).items()
            if v is not None
        },
        note=(body.note or "").strip() or None if body.action == "dismiss" else None,
        attributes=body.attributes or None,
    )
    db.commit()
    return BulkOut(count=count)


class CompleteIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    # The sighting that justifies it, when there is one (e.g. a review item).
    sighting_id: int | None = None
    sighting_updated_at: AwareDatetime | None = None


def _require_completion_permission(db: Db, manager: Manager) -> None:
    if get_setting(db, "claims.manual_completion_role") == "admin":
        require_admin(manager)


@router.post("/claims/{claim_id}/complete")
def complete_manually(claim_id: int, body: CompleteIn, db: Db, manager: Manager) -> dict:
    _require_completion_permission(db, manager)
    reason = body.reason.strip()
    if not reason:
        raise ClaimError(422, "reason_required", "Give a reason for completing the claim.")
    sighting = release = None
    if body.sighting_id is not None:
        sighting = _locked_sighting(db, body.sighting_id)
        _not_withdrawn(sighting)
        _require_sighting_revision(sighting, body.sighting_updated_at)
        release = db.get(Release, sighting.release_id) if sighting.release_id else None
    claim = _complete_manually(db, manager, claim_id, reason, sighting=sighting, release=release)
    db.commit()
    return {"id": claim.id, "state": claim.state}


def _complete_manually(
    db: Db,
    manager: User,
    claim_id: int,
    reason: str,
    *,
    sighting: Sighting | None = None,
    release: Release | None = None,
) -> Claim:
    claim = complete_claim(
        db,
        claim_id,
        mode="manual",
        reason=reason,
        actor=manager,
        release=release,
        sighting=sighting,
    )
    if claim is None:
        if db.get(Claim, claim_id) is None:
            raise ClaimError(404, "not_found", "No such claim.")
        raise ClaimError(409, "not_active", "This claim is no longer active.")
    activity.record(
        db,
        manager,
        "claim.completed",
        activity.claim_target(claim),
        reason=reason,
        sighting=sighting.raw_name if sighting is not None else None,
        **activity.claim_details(db, claim),
    )
    if sighting is not None:
        sighting.match_status = "matched"
        sighting.match_reason = "completed"
        sighting.match_detail = f"Completed by {manager.username}: {reason}"
        sighting.claim_id = claim.id
        sighting.matched_at = func.now()
    return claim


class CompletionRequestOut(BaseModel):
    claim_id: int
    title: str
    season_number: int | None
    variant_label: str
    member: str
    requested_at: datetime
    reason: str
    release_url: str | None


@router.get("/completion-requests", response_model=list[CompletionRequestOut])
def completion_requests(db: Db, manager: Manager) -> list[CompletionRequestOut]:
    _require_completion_permission(db, manager)
    profile = current_profile(db)
    rows = db.execute(
        select(Claim, User.username)
        .join(User, User.id == Claim.member_id)
        .where(Claim.state == "active", Claim.completion_requested_at.is_not(None))
        .order_by(Claim.completion_requested_at, Claim.id)
        .limit(50)
    )
    return [
        CompletionRequestOut(
            claim_id=claim.id,
            title=claim.title_snapshot,
            season_number=claim.season_number,
            variant_label=profile.label_or_key(claim.variant_key),
            member=member,
            requested_at=claim.completion_requested_at,
            reason=claim.completion_request_reason,
            release_url=claim.completion_request_url,
        )
        for claim, member in rows
    ]


class CompletionDecisionIn(BaseModel):
    requested_at: AwareDatetime
    decision: Literal["approve", "decline"]
    reason: str | None = Field(default=None, max_length=500)


@router.post("/claims/{claim_id}/completion-decision", status_code=status.HTTP_204_NO_CONTENT)
def review_completion_request(
    claim_id: int, body: CompletionDecisionIn, db: Db, manager: Manager
) -> None:
    _require_completion_permission(db, manager)
    claim = _locked_claim(db, claim_id)
    _require_active(claim)
    request_reason = claim.completion_request_reason
    if claim.completion_requested_at != body.requested_at or request_reason is None:
        raise ClaimError(
            409, "completion_request_changed", "This request has changed. Reload the queue."
        )
    if body.decision == "approve":
        _complete_manually(db, manager, claim_id, request_reason)
    else:
        reason = (body.reason or "").strip()
        if not reason:
            raise ClaimError(422, "reason_required", "Give a reason for declining the request.")
        activity.record(
            db,
            manager,
            "claim.completion_declined",
            activity.claim_target(claim),
            reason=reason,
            **activity.claim_details(db, claim),
        )
        notify_owner(
            db,
            claim,
            manager,
            kind="completion_declined",
            title="Completion request declined",
            message=f"Your request to complete {describe_claim(db, claim)} was declined. Reason: {reason}",
        )
        claim.clear_completion_request()
    db.commit()


# ---------------------------------------------------------------- deliveries


class ConsumerOut(BaseModel):
    name: str
    enabled: bool
    first_seen_at: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    pending: int
    failed: int
    delivered: int


@router.get("/consumers", response_model=list[ConsumerOut])
def list_consumers(db: Db, _manager: Manager) -> list[ConsumerOut]:
    counts: dict[tuple[str, str], int] = {
        (c, s): n
        for c, s, n in db.execute(
            select(OutboxDelivery.consumer, OutboxDelivery.status, func.count()).group_by(
                OutboxDelivery.consumer, OutboxDelivery.status
            )
        )
    }
    rows = {c.name: c for c in db.scalars(select(Consumer))}
    enabled = set(enabled_names())
    out = []
    for name in sorted(set(rows) | enabled):
        c = rows.get(name)
        out.append(
            ConsumerOut(
                name=name,
                enabled=name in enabled,
                first_seen_at=c.first_seen_at if c else None,
                last_success_at=c.last_success_at if c else None,
                last_error_at=c.last_error_at if c else None,
                last_error=CONSUMER_ERROR if c and c.last_error else None,
                pending=counts.get((name, "pending"), 0),
                failed=counts.get((name, "failed"), 0),
                delivered=counts.get((name, "delivered"), 0),
            )
        )
    return out


class DeliveryOut(BaseModel):
    id: int
    event_id: uuid.UUID
    consumer: str
    status: str
    attempts: int
    next_attempt_at: datetime
    last_error: str | None
    delivered_at: datetime | None
    event_type: str
    claim_id: int | None
    title: str | None
    created_at: datetime


DeliveryStatus = Literal["pending", "delivered", "failed"]


@router.get("/deliveries", response_model=list[DeliveryOut])
def list_deliveries(
    db: Db,
    _manager: Manager,
    status_: DeliveryStatus | None = Query(default="failed", alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[DeliveryOut]:
    claim = aliased(Claim)
    stmt = (
        select(
            OutboxDelivery,
            OutboxEvent.type,
            OutboxEvent.claim_id,
            OutboxEvent.created_at,
            claim.title_snapshot,
        )
        .join(OutboxEvent, OutboxEvent.id == OutboxDelivery.event_id)
        .outerjoin(claim, claim.id == OutboxEvent.claim_id)
        .order_by(OutboxEvent.created_at.desc(), OutboxDelivery.id.desc())
        .limit(limit)
    )
    if status_ is not None:
        stmt = stmt.where(OutboxDelivery.status == status_)
    return [
        DeliveryOut(
            id=d.id,
            event_id=d.event_id,
            consumer=d.consumer,
            status=d.status,
            attempts=d.attempts,
            next_attempt_at=d.next_attempt_at,
            last_error=DELIVERY_ERROR if d.last_error else None,
            delivered_at=d.delivered_at,
            event_type=event_type,
            claim_id=claim_id,
            title=title,
            created_at=created_at,
        )
        for d, event_type, claim_id, created_at, title in db.execute(stmt)
    ]


@router.post("/deliveries/{delivery_id}/retry", status_code=204)
def retry(delivery_id: int, db: Db, manager: Manager) -> None:
    if not retry_delivery(db, delivery_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such undelivered delivery.")
    delivery = db.get(OutboxDelivery, delivery_id)
    label = f"#{delivery_id}" + (f" to {delivery.consumer}" if delivery else "")
    activity.record(db, manager, "delivery.retried", ("delivery", delivery_id, label))
    db.commit()
