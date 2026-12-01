"""Variant profiles: what distinguishes one claimable release from another.

A profile has attributes (e.g. resolution, dynamic range), each with a fixed
list of values, and an explicit list of enabled variants (one value per
attribute). Profiles are versioned and immutable; a change creates a new version.

The canonical `variant_key` of a variant is its `attribute=value` pairs sorted
by attribute and joined with `|`, e.g. `dr=hdr|res=2160p`. `variant_key()` is
the only function that builds one.

Changing the profile re-keys active claims and releases by projecting their
attributes onto the new profile (PROJECT_PLAN.md, "Claim uniqueness"). Claims
that would collide, or no longer fit, keep their old key and are listed for
manager review. Nothing is cancelled automatically.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from claims.models import Claim, Release, VariantProfile

# Profile changes take this lock exclusively; claim creation takes it shared.
PROFILE_LOCK_ID = 7_340_004
SLUG = r"^[a-z0-9][a-z0-9-]{0,31}$"
MAX_ATTRIBUTES = 8
MAX_VARIANTS = 64

# ---------------------------------------------------------------- definition


class ValueDef(BaseModel):
    key: str = Field(pattern=SLUG)
    label: str = Field(min_length=1, max_length=40)


class AttributeDef(BaseModel):
    key: str = Field(pattern=SLUG)
    label: str = Field(min_length=1, max_length=40)
    values: list[ValueDef] = Field(min_length=1, max_length=32)
    # Used when re-keying from an older profile that lacked this attribute.
    default: str | None = None

    @model_validator(mode="after")
    def _check(self) -> AttributeDef:
        keys = [v.key for v in self.values]
        if len(set(keys)) != len(keys):
            raise ValueError(f"attribute {self.key!r} has duplicate values")
        if self.default is not None and self.default not in keys:
            raise ValueError(f"default of {self.key!r} must be one of its values")
        return self


class ProfileDef(BaseModel):
    attributes: list[AttributeDef] = Field(min_length=1, max_length=MAX_ATTRIBUTES)
    # Each variant assigns exactly one value to every attribute.
    variants: list[dict[str, str]] = Field(min_length=1, max_length=MAX_VARIANTS)

    @model_validator(mode="after")
    def _check(self) -> ProfileDef:
        attrs = {a.key: {v.key for v in a.values} for a in self.attributes}
        if len(attrs) != len(self.attributes):
            raise ValueError("duplicate attribute keys")
        seen = set()
        for variant in self.variants:
            if set(variant) != set(attrs):
                raise ValueError(f"variant {variant} must set exactly: {sorted(attrs)}")
            for attr, value in variant.items():
                if value not in attrs[attr]:
                    raise ValueError(f"{value!r} is not a value of {attr!r}")
            key = variant_key(variant)
            if key in seen:
                raise ValueError(f"duplicate variant {key}")
            seen.add(key)
        return self


# ---------------------------------------------------------------- keys


def variant_key(assignment: dict[str, str]) -> str:
    return "|".join(f"{k}={assignment[k]}" for k in sorted(assignment))


_PAIR = re.compile(r"^([a-z0-9][a-z0-9-]*)=([a-z0-9][a-z0-9-]*)$")


def parse_key(key: str) -> dict[str, str]:
    out = {}
    for part in key.split("|"):
        m = _PAIR.match(part)
        if not m:
            raise ValueError(f"malformed variant key {key!r}")
        out[m.group(1)] = m.group(2)
    return out


DEFAULT_PROFILE = ProfileDef(
    attributes=[
        AttributeDef(
            key="res",
            label="Resolution",
            values=[ValueDef(key="1080p", label="1080p"), ValueDef(key="2160p", label="2160p")],
        )
    ],
    variants=[{"res": "1080p"}, {"res": "2160p"}],
)

# ---------------------------------------------------------------- loaded profile


@dataclass(frozen=True)
class Variant:
    key: str
    label: str
    assignment: dict[str, str]


@dataclass(frozen=True)
class Profile:
    version: int
    definition: ProfileDef
    variants: tuple[Variant, ...] = field(default=())

    @classmethod
    def build(cls, version: int, definition: ProfileDef) -> Profile:
        labels = {a.key: {v.key: v.label for v in a.values} for a in definition.attributes}
        variants = tuple(
            Variant(
                key=variant_key(v),
                # Attribute order as the manager defined it, e.g. "2160p · HDR".
                label=" · ".join(labels[a.key][v[a.key]] for a in definition.attributes),
                assignment=dict(v),
            )
            for v in definition.variants
        )
        return cls(version=version, definition=definition, variants=variants)

    @property
    def keys(self) -> set[str]:
        return {v.key for v in self.variants}

    def project(self, key: str) -> str | None:
        """Map a key from any profile onto this one, or None if it does not fit."""
        try:
            old = parse_key(key)
        except ValueError:
            return None
        new = {}
        for attr in self.definition.attributes:
            value = old.get(attr.key, attr.default)
            if value is None:
                return None
            new[attr.key] = value
        candidate = variant_key(new)
        return candidate if candidate in self.keys else None


def current_profile(db: Session) -> Profile:
    row = db.scalar(select(VariantProfile).order_by(VariantProfile.version.desc()).limit(1))
    if row is None:  # migrations seed version 1; this only guards a broken install
        return Profile.build(0, DEFAULT_PROFILE)
    return Profile.build(row.version, ProfileDef.model_validate(row.definition))


# ---------------------------------------------------------------- changing the profile


@dataclass
class ReviewItem:
    claim_id: int
    variant_key: str
    reason: str  # "collision" | "not_in_profile"
    proposed_key: str | None = None


@dataclass
class ProfileChange:
    version: int
    rekeyed_claims: int = 0
    rekeyed_releases: int = 0
    review: list[ReviewItem] = field(default_factory=list)


def apply_profile(
    db: Session, definition: ProfileDef, actor_id: int | None, *, dry_run: bool = False
) -> ProfileChange:
    """Create a new profile version and re-key active claims and releases.

    With dry_run, computes the report and changes nothing (the caller rolls back).
    """
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": PROFILE_LOCK_ID})
    current = current_profile(db)
    new = Profile.build(current.version + 1, definition)
    change = ProfileChange(version=new.version)

    claims = db.execute(
        select(Claim.id, Claim.media_type, Claim.tmdb_id, Claim.season_number, Claim.variant_key)
        .where(Claim.state == "active")
        .order_by(Claim.id)
    ).all()

    targets: dict[int, str] = {}
    by_unit: dict[tuple, list[int]] = defaultdict(list)
    for c in claims:
        proposed = new.project(c.variant_key)
        if proposed is None:
            change.review.append(ReviewItem(c.id, c.variant_key, "not_in_profile"))
            continue
        targets[c.id] = proposed
        by_unit[(c.media_type, c.tmdb_id, c.season_number, proposed)].append(c.id)

    # Several active claims landing on one unit of work: none of them moves.
    for ids in by_unit.values():
        if len(ids) > 1:
            for cid in ids:
                old = next(c.variant_key for c in claims if c.id == cid)
                change.review.append(ReviewItem(cid, old, "collision", targets.pop(cid)))

    # A claim that stays on its old key still occupies that key, so another
    # claim may not move onto it. Blocking one claim can block another, so
    # repeat until nothing changes.
    while True:
        stuck = {
            (c.media_type, c.tmdb_id, c.season_number, c.variant_key)
            for c in claims
            if c.id not in targets
        }
        blocked = [
            c
            for c in claims
            if c.id in targets
            and targets[c.id] != c.variant_key
            and (c.media_type, c.tmdb_id, c.season_number, targets[c.id]) in stuck
        ]
        if not blocked:
            break
        for c in blocked:
            change.review.append(ReviewItem(c.id, c.variant_key, "collision", targets.pop(c.id)))

    moving = dict(targets)
    change.rekeyed_claims = sum(
        1 for c in claims if c.id in moving and moving[c.id] != c.variant_key
    )

    releases = db.execute(select(Release.id, Release.variant_key)).all()
    release_moves = {}
    for r in releases:
        proposed = new.project(r.variant_key)
        if proposed is not None and proposed != r.variant_key:
            release_moves[r.id] = proposed
    change.rekeyed_releases = len(release_moves)
    change.review.sort(key=lambda item: item.claim_id)

    if dry_run:
        return change

    db.add(
        VariantProfile(
            version=new.version, definition=definition.model_dump(), created_by_id=actor_id
        )
    )
    if moving:
        # Two phases so a swap between claims never trips the unique index mid-update.
        ids = list(moving)
        db.execute(
            update(Claim).where(Claim.id.in_(ids)).values(variant_key=text("'~rekey~' || id::text"))
        )
        db.execute(
            update(Claim),
            [
                {"id": cid, "variant_key": key, "profile_version": new.version}
                for cid, key in moving.items()
            ],
        )
    if release_moves:
        db.execute(
            update(Release), [{"id": rid, "variant_key": key} for rid, key in release_moves.items()]
        )
    db.flush()
    return change


def review_items(db: Session) -> list[ReviewItem]:
    """Active claims whose key is not a variant of the current profile."""
    profile = current_profile(db)
    rows = db.execute(
        select(Claim.id, Claim.variant_key).where(Claim.state == "active").order_by(Claim.id)
    ).all()
    out = []
    for cid, key in rows:
        if key not in profile.keys:
            proposed = profile.project(key)
            out.append(
                ReviewItem(cid, key, "collision" if proposed else "not_in_profile", proposed)
            )
    return out
