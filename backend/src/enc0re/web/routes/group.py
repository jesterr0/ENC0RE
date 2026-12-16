"""Group configuration: name, claimable scopes, and the variant profile."""

from typing import Annotated, Literal, get_args

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from enc0re import activity
from enc0re.auth import totp
from enc0re.claiming import clear_deadlines
from enc0re.matching.match import project_evidence, read_name
from enc0re.matching.queue import requeue
from enc0re.models import Claim, User
from enc0re.settings import NAV_ITEMS, enabled_scopes, get_setting, nav_hidden, set_setting
from enc0re.variants import (
    ATTRIBUTE_PRESETS,
    QUALIFIER_PRESETS,
    AttributeDef,
    Profile,
    ProfileChange,
    ProfileDef,
    QualifierDef,
    ValueDef,
    apply_profile,
    current_profile,
    parse_key,
    review_items,
)
from enc0re.web.deps import Admin, CurrentUser, Db, Manager

router = APIRouter(tags=["group"])

Scope = Literal["movie", "season"]


class VariantOut(BaseModel):
    key: str
    label: str
    assignment: dict[str, str]


class ProfileOut(BaseModel):
    version: int
    # What a manager edits and saves: without the custom values.
    definition: ProfileDef
    # Values members typed in when claiming, by qualifier key. The claim form
    # offers them next to the definition's own.
    custom_values: dict[str, list[ValueDef]] = {}
    variants: list[VariantOut]
    # Attributes (resolution, dynamic range) and qualifier lists (cuts, extras) a
    # manager can start from.
    attribute_presets: list[AttributeDef] = ATTRIBUTE_PRESETS
    qualifier_presets: list[QualifierDef] = QUALIFIER_PRESETS


ManualCompletionRole = Literal["manager", "admin"]
ReleaseRule = Literal["warn", "block"]
UntaggedRule = Literal["review", "ignore"]
TwoFactorLevel = Literal["off", "managers", "everyone"]
# Header links a manager can hide from members (enc0re.settings.NAV_ITEMS).
NavItem = Literal[
    "suggestions",
    "requests",
    "history",
    "contribution",
    "releases",
    "stats",
    "forum",
    "lists",
    "tools",
    "docs",
]
assert set(get_args(NavItem)) == set(NAV_ITEMS)


class GroupOut(BaseModel):
    name: str
    scopes: list[Scope]
    active_limit: int | None
    existing_release_rule: ReleaseRule
    lifetime_days: int | None
    reminder_days: int
    group_tags: list[str]
    untagged: UntaggedRule
    tolerance_hours: float
    manual_completion_role: ManualCompletionRole
    catalog_refresh_hours: int
    # Who must use two-factor login (docs/scope/two-factor.md).
    require_two_factor: TwoFactorLevel
    # Header links members don't see.
    nav_hidden: list[NavItem]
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
    # Release group tags whose releases complete claims. Changing them, or the
    # tolerance, sends sightings in review (and ignored ones) back to matching.
    group_tags: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, max_length=32
    )
    # What a release name with no group tag does. Changing it rematches like the tags.
    untagged: UntaggedRule | None = None
    tolerance_hours: float | None = Field(default=None, ge=0, le=168)
    manual_completion_role: ManualCompletionRole | None = None
    catalog_refresh_hours: int | None = Field(default=None, ge=1, le=168)
    require_two_factor: TwoFactorLevel | None = None
    nav_hidden: list[NavItem] | None = None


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
        definition=p.base_definition(),
        custom_values={
            q.key: [v for v in q.values if (q.key, v.key) in p.custom]
            for q in p.definition.qualifiers
            if any((q.key, v.key) in p.custom for v in q.values)
        },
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
        group_tags=get_setting(db, "matching.group_tags"),
        untagged=get_setting(db, "matching.untagged"),
        tolerance_hours=get_setting(db, "matching.tolerance_hours"),
        manual_completion_role=get_setting(db, "claims.manual_completion_role"),
        catalog_refresh_hours=get_setting(db, "catalog.refresh_interval_hours"),
        require_two_factor=totp.required_level(db),
        nav_hidden=nav_hidden(db),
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
def update_group(body: GroupPatch, db: Db, manager: Admin) -> GroupOut:
    with activity.watch_settings(db, manager, "settings.group", GROUP_SETTING_KEYS):
        _apply_group(body, db, manager)
    db.commit()
    return _group_out(db)


GROUP_SETTING_KEYS = (
    "group.name",
    "claims.scopes",
    "claims.active_limit",
    "claims.existing_release_rule",
    "claims.lifetime_days",
    "claims.reminder_days",
    "claims.manual_completion_role",
    "matching.group_tags",
    "matching.untagged",
    "matching.tolerance_hours",
    "catalog.refresh_interval_hours",
    "auth.require_two_factor",
    "nav.hidden",
)


def _apply_group(body: GroupPatch, db: Db, manager: Admin) -> None:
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
        if body.lifetime_days is None and get_setting(db, "claims.lifetime_days") is not None:
            # Claims no longer expire, so the ones that would have don't either.
            clear_deadlines(db)
        set_setting(db, "claims.lifetime_days", body.lifetime_days, actor_id=manager.id)
    if body.reminder_days is not None:
        set_setting(db, "claims.reminder_days", body.reminder_days, actor_id=manager.id)
    if body.manual_completion_role is not None:
        set_setting(db, "claims.manual_completion_role", body.manual_completion_role, manager.id)
    if body.group_tags is not None:
        tags = sorted({t.strip() for t in body.group_tags if t.strip()}, key=str.lower)
        if tags != get_setting(db, "matching.group_tags"):
            set_setting(db, "matching.group_tags", tags, actor_id=manager.id)
            requeue(db, statuses=("unresolved", "ignored"))
    if body.untagged is not None and body.untagged != get_setting(db, "matching.untagged"):
        set_setting(db, "matching.untagged", body.untagged, actor_id=manager.id)
        requeue(db, statuses=("unresolved", "ignored"))
    if body.tolerance_hours is not None and body.tolerance_hours != get_setting(
        db, "matching.tolerance_hours"
    ):
        set_setting(db, "matching.tolerance_hours", body.tolerance_hours, actor_id=manager.id)
        requeue(db, statuses=("unresolved",))
    if body.catalog_refresh_hours is not None:
        set_setting(
            db, "catalog.refresh_interval_hours", body.catalog_refresh_hours, actor_id=manager.id
        )
    if body.require_two_factor is not None:
        # A manager can't lock themselves out of every page but Account.
        if totp.required_for(manager, body.require_two_factor) and not manager.two_factor_enabled:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Turn on two-factor login for your own account first."
            )
        set_setting(db, "auth.require_two_factor", body.require_two_factor, actor_id=manager.id)
    if body.nav_hidden is not None:
        hidden = [k for k in NAV_ITEMS if k in body.nav_hidden]
        set_setting(db, "nav.hidden", hidden, actor_id=manager.id)


@router.post("/variant-profile/preview", response_model=ProfileChangeOut)
def preview_profile(body: ProfileDef, db: Db, manager: Admin) -> ProfileChangeOut:
    """What applying this profile would do. Changes nothing."""
    change = apply_profile(db, body, manager.id, dry_run=True)
    out = _change_out(db, change)
    db.rollback()
    return out


@router.put("/variant-profile", response_model=ProfileChangeOut)
def replace_profile(body: ProfileDef, db: Db, manager: Admin) -> ProfileChangeOut:
    change = apply_profile(db, body, manager.id)
    activity.record(
        db,
        manager,
        "settings.variant_profile",
        ("site", None, f"version {change.version}"),
        rekeyed_claims=change.rekeyed_claims or None,
        rekeyed_releases=change.rekeyed_releases or None,
    )
    # Attributes and qualifiers decide what a release name means: match again
    # what waits for review or was ignored (completed claims never reopen).
    requeue(db, statuses=("unresolved", "ignored"))
    out = _change_out(db, change)
    db.commit()
    return out


class TryNameIn(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    # An unsaved profile to try; the current one when left out.
    definition: ProfileDef | None = None


class TryNameOut(BaseModel):
    # What the parser read: attribute or qualifier key -> values found.
    attributes: dict[str, list[str]]
    group: str | None
    scope: str | None
    season: int | None
    # ok (one variant) | ambiguous | none (fits no variant) | missing (an attribute
    # with no value and no default).
    outcome: str
    variants: list[VariantOut]
    missing: str | None


@router.post("/variant-profile/try", response_model=TryNameOut)
def try_name(body: TryNameIn, db: Db, _manager: Admin) -> TryNameOut:
    """Read a release name the way matching would, against the current profile or a
    draft, so a manager can check labels and aliases before saving. Reads the
    whole name: the real matcher also skips the title once it knows it."""
    profile = Profile.build(0, body.definition) if body.definition else current_profile(db)
    evidence = read_name(profile, body.name, None)
    outcome, keys, missing = project_evidence(profile, evidence)
    return TryNameOut(
        attributes=evidence.attributes,
        group=evidence.group,
        scope=evidence.scope,
        season=evidence.season,
        outcome=outcome,
        variants=[
            VariantOut(key=k, label=profile.label_or_key(k), assignment=parse_key(k)) for k in keys
        ],
        missing=missing,
    )


@router.get("/variant-profile/review", response_model=list[ReviewItemOut])
def profile_review(db: Db, _manager: Manager) -> list[ReviewItemOut]:
    """Active claims whose variant is not part of the current profile."""
    return _with_claim_details(db, review_items(db))
