"""Group configuration: name, claimable scopes, and the variant profile."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from claims.models import Claim, User
from claims.settings import enabled_scopes, get_setting, set_setting
from claims.variants import (
    ProfileChange,
    ProfileDef,
    apply_profile,
    current_profile,
    review_items,
)
from claims.web.deps import CurrentUser, Db, Manager

router = APIRouter(tags=["group"])

Scope = Literal["movie", "season"]


class VariantOut(BaseModel):
    key: str
    label: str
    assignment: dict[str, str]


class ProfileOut(BaseModel):
    version: int
    definition: ProfileDef
    variants: list[VariantOut]


ReleaseRule = Literal["warn", "block"]


class GroupOut(BaseModel):
    name: str
    scopes: list[Scope]
    active_limit: int | None
    existing_release_rule: ReleaseRule
    lifetime_days: int | None
    reminder_days: int
    profile: ProfileOut


class GroupPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    scopes: list[Scope] | None = Field(default=None, min_length=1)
    # Send null for "no limit". Omit the field to leave it unchanged.
    active_limit: int | None = Field(default=None, ge=1, le=1000)
    existing_release_rule: ReleaseRule | None = None
    # Send null for "claims never expire". Applies to new claims and renewals.
    lifetime_days: int | None = Field(default=None, ge=1, le=3650)
    reminder_days: int | None = Field(default=None, ge=0, le=365)


class ReviewItemOut(BaseModel):
    claim_id: int
    variant_key: str
    reason: Literal["collision", "not_in_profile"]
    proposed_key: str | None
    member: str | None = None
    title: str | None = None
    media_type: str | None = None
    season_number: int | None = None


class ProfileChangeOut(BaseModel):
    version: int
    rekeyed_claims: int
    rekeyed_releases: int
    review: list[ReviewItemOut]


def _profile_out(db: Db) -> ProfileOut:
    p = current_profile(db)
    return ProfileOut(
        version=p.version,
        definition=p.definition,
        variants=[
            VariantOut(key=v.key, label=v.label, assignment=v.assignment) for v in p.variants
        ],
    )


def _group_out(db: Db) -> GroupOut:
    return GroupOut(
        name=get_setting(db, "group.name"),
        scopes=enabled_scopes(db),
        active_limit=get_setting(db, "claims.active_limit"),
        existing_release_rule=get_setting(db, "claims.existing_release_rule"),
        lifetime_days=get_setting(db, "claims.lifetime_days"),
        reminder_days=get_setting(db, "claims.reminder_days"),
        profile=_profile_out(db),
    )


def _with_claim_details(db: Db, items) -> list[ReviewItemOut]:
    ids = [i.claim_id for i in items]
    details = {
        row.id: row
        for row in db.execute(
            select(
                Claim.id, Claim.title_snapshot, Claim.media_type, Claim.season_number, User.username
            )
            .join(User, User.id == Claim.member_id)
            .where(Claim.id.in_(ids))
        )
    }
    out = []
    for item in items:
        d = details.get(item.claim_id)
        out.append(
            ReviewItemOut(
                claim_id=item.claim_id,
                variant_key=item.variant_key,
                reason=item.reason,
                proposed_key=item.proposed_key,
                member=d.username if d else None,
                title=d.title_snapshot if d else None,
                media_type=d.media_type if d else None,
                season_number=d.season_number if d else None,
            )
        )
    return out


def _change_out(db: Db, change: ProfileChange) -> ProfileChangeOut:
    return ProfileChangeOut(
        version=change.version,
        rekeyed_claims=change.rekeyed_claims,
        rekeyed_releases=change.rekeyed_releases,
        review=_with_claim_details(db, change.review),
    )


@router.get("/group", response_model=GroupOut)
def get_group(db: Db, _user: CurrentUser) -> GroupOut:
    return _group_out(db)


@router.patch("/group", response_model=GroupOut)
def update_group(body: GroupPatch, db: Db, manager: Manager) -> GroupOut:
    if body.name is not None:
        set_setting(db, "group.name", body.name.strip(), actor_id=manager.id)
    if body.scopes is not None:
        set_setting(db, "claims.scopes", sorted(set(body.scopes)), actor_id=manager.id)
    if "active_limit" in body.model_fields_set:
        set_setting(db, "claims.active_limit", body.active_limit, actor_id=manager.id)
    if body.existing_release_rule is not None:
        set_setting(
            db, "claims.existing_release_rule", body.existing_release_rule, actor_id=manager.id
        )
    if "lifetime_days" in body.model_fields_set:
        set_setting(db, "claims.lifetime_days", body.lifetime_days, actor_id=manager.id)
    if body.reminder_days is not None:
        set_setting(db, "claims.reminder_days", body.reminder_days, actor_id=manager.id)
    db.commit()
    return _group_out(db)


@router.post("/variant-profile/preview", response_model=ProfileChangeOut)
def preview_profile(body: ProfileDef, db: Db, manager: Manager) -> ProfileChangeOut:
    """What applying this profile would do. Changes nothing."""
    change = apply_profile(db, body, manager.id, dry_run=True)
    out = _change_out(db, change)
    db.rollback()
    return out


@router.put("/variant-profile", response_model=ProfileChangeOut)
def replace_profile(body: ProfileDef, db: Db, manager: Manager) -> ProfileChangeOut:
    change = apply_profile(db, body, manager.id)
    out = _change_out(db, change)
    db.commit()
    return out


@router.get("/variant-profile/review", response_model=list[ReviewItemOut])
def profile_review(db: Db, _manager: Manager) -> list[ReviewItemOut]:
    """Active claims whose variant is not part of the current profile."""
    return _with_claim_details(db, review_items(db))
