"""Claim eligibility, creation, cancellation, and the member's active claims."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from claims.claiming import (
    Work,
    cancel_claim,
    check_work,
    create_claim,
    extend_claim,
    renew_claim,
)
from claims.models import Claim, User
from claims.settings import get_setting
from claims.variants import current_profile
from claims.web.deps import CurrentUser, Db, Manager

router = APIRouter(tags=["claims"])

MediaType = Literal["movie", "tv"]


class WorkIn(BaseModel):
    media_type: MediaType
    tmdb_id: int = Field(ge=1)
    season_number: int | None = Field(default=None, ge=0)
    variant_key: str = Field(min_length=1, max_length=255)

    def work(self) -> Work:
        return Work(self.media_type, self.tmdb_id, self.season_number, self.variant_key)


class ClaimIn(WorkIn):
    # Required when a release of the variant already exists and the rule is "warn".
    confirm: bool = False


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ExtendIn(BaseModel):
    days: int = Field(ge=1, le=365)
    reason: str = Field(min_length=1, max_length=500)


class ReleaseOut(BaseModel):
    id: int
    title: str
    first_seen_at: datetime


class EligibilityOut(BaseModel):
    title: str
    variant_label: str
    owner: str | None
    owner_since: datetime | None
    releases: list[ReleaseOut]
    existing_release_rule: Literal["warn", "block"]
    active_claims: int
    claim_limit: int | None
    # None when the member can claim; otherwise the code create would return.
    blocked: str | None
    blocked_message: str | None
    needs_confirmation: bool


class ClaimOut(BaseModel):
    id: int
    member: str
    media_type: MediaType
    tmdb_id: int
    season_number: int | None
    variant_key: str
    variant_label: str
    title: str
    state: str
    created_at: datetime
    renewed_at: datetime | None
    expires_at: datetime | None
    # True when an active claim expires within the group's reminder window.
    expiring_soon: bool
    closed_at: datetime | None
    close_reason: str | None


def claim_out(db: Db, claim: Claim) -> ClaimOut:
    labels = {v.key: v.label for v in current_profile(db).variants}
    member = db.get(User, claim.member_id)
    reminder = timedelta(days=get_setting(db, "claims.reminder_days"))
    expiring_soon = (
        claim.state == "active"
        and claim.expires_at is not None
        and claim.expires_at - datetime.now(UTC) <= reminder
    )
    return ClaimOut(
        id=claim.id,
        member=member.username if member else "",
        media_type=claim.media_type,
        tmdb_id=claim.tmdb_id,
        season_number=claim.season_number,
        variant_key=claim.variant_key,
        variant_label=labels.get(claim.variant_key, claim.variant_key),
        title=claim.title_snapshot,
        state=claim.state,
        created_at=claim.created_at,
        renewed_at=claim.renewed_at,
        expires_at=claim.expires_at,
        expiring_soon=expiring_soon,
        closed_at=claim.closed_at,
        close_reason=claim.close_reason,
    )


@router.get("/claims/check", response_model=EligibilityOut)
def check(
    db: Db,
    user: CurrentUser,
    media_type: MediaType,
    tmdb_id: int = Query(ge=1),
    variant_key: str = Query(min_length=1, max_length=255),
    season_number: int | None = Query(default=None, ge=0),
) -> EligibilityOut:
    """What the claim form shows. Uses the same calculation as POST /claims."""
    elig = check_work(db, user, Work(media_type, tmdb_id, season_number, variant_key))
    blocked = elig.blocked_reason
    return EligibilityOut(
        title=elig.title,
        variant_label=elig.variant_label,
        owner=elig.owner,
        owner_since=elig.owner_since,
        releases=[
            ReleaseOut(id=r.id, title=r.title, first_seen_at=r.first_seen_at) for r in elig.releases
        ],
        existing_release_rule=elig.release_rule,
        active_claims=elig.active_claims,
        claim_limit=elig.claim_limit,
        blocked=blocked.code if blocked else None,
        blocked_message=blocked.message if blocked else None,
        needs_confirmation=elig.needs_confirmation,
    )


@router.post("/claims", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
def claim(body: ClaimIn, db: Db, user: CurrentUser) -> ClaimOut:
    created = create_claim(db, user, body.work(), confirm=body.confirm)
    db.commit()
    db.refresh(created)
    return claim_out(db, created)


@router.post("/claims/{claim_id}/cancel", response_model=ClaimOut)
def cancel(claim_id: int, body: CancelIn, db: Db, user: CurrentUser) -> ClaimOut:
    canceled = cancel_claim(db, claim_id, user, body.reason)
    db.commit()
    return claim_out(db, canceled)


@router.post("/claims/{claim_id}/renew", response_model=ClaimOut)
def renew(claim_id: int, db: Db, user: CurrentUser) -> ClaimOut:
    renewed = renew_claim(db, claim_id, user)
    db.commit()
    return claim_out(db, renewed)


@router.post("/claims/{claim_id}/extend", response_model=ClaimOut)
def extend(claim_id: int, body: ExtendIn, db: Db, manager: Manager) -> ClaimOut:
    extended = extend_claim(db, claim_id, manager, body.days, body.reason)
    db.commit()
    return claim_out(db, extended)


@router.get("/claims/active", response_model=list[ClaimOut])
def all_active(db: Db, _manager: Manager) -> list[ClaimOut]:
    """Every active claim, soonest expiry first (managers)."""
    rows = db.scalars(
        select(Claim)
        .where(Claim.state == "active")
        .order_by(Claim.expires_at.asc().nulls_last(), Claim.created_at, Claim.id)
    ).all()
    return [claim_out(db, c) for c in rows]


@router.get("/me/claims", response_model=list[ClaimOut])
def my_claims(db: Db, user: CurrentUser) -> list[ClaimOut]:
    """The member's active claims, soonest expiry first, then newest."""
    rows = db.scalars(
        select(Claim)
        .where(Claim.member_id == user.id, Claim.state == "active")
        .order_by(Claim.expires_at.asc().nulls_last(), Claim.created_at.desc(), Claim.id.desc())
    ).all()
    return [claim_out(db, c) for c in rows]
