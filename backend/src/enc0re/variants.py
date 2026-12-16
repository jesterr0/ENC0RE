"""Variant profiles: what distinguishes one claimable release from another.

A profile has attributes (e.g. resolution, dynamic range), each with a fixed
list of values, and an explicit list of enabled variants (one value per
attribute). Profiles are versioned and immutable; a change creates a new version.

The canonical `variant_key` of a variant is its `attribute=value` pairs sorted
by attribute and joined with `|`, e.g. `dr=hdr|res=2160p`. `variant_key()` is
the only function that builds one.

Qualifiers (cuts, extras; docs/reference/decisions/0003-variant-qualifiers.md) are
optional attributes outside the enumerated variants: any variant may carry at
most one value of each qualifier, or none. A qualifier with a value joins the
key like any attribute (`cut=directors|res=2160p`); without one it is left
out, so a plain variant's key never changes. The 64-variant cap counts base
variants only.

Changing the profile re-keys active claims and releases by projecting their
attributes onto the new profile (PROJECT_PLAN.md, "Claim uniqueness"). Claims
that would collide, or no longer fit, keep their old key and are listed for
manager review. Nothing is cancelled automatically.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from enc0re.models import Claim, CustomQualifierValue, Release, VariantProfile

# Profile changes take this lock exclusively; claim creation takes it shared.
PROFILE_LOCK_ID = 7_340_004
SLUG = r"^[a-z0-9][a-z0-9-]{0,31}$"
SLUG_RE = re.compile(SLUG)
MAX_ATTRIBUTES = 8
MAX_VARIANTS = 64
MAX_QUALIFIERS = 4
MAX_QUALIFIER_VALUES = 64
MAX_ALIASES = 16
# Custom values (typed in by members) per qualifier.
MAX_CUSTOM_VALUES = 100

# ---------------------------------------------------------------- definition


def alias_words(text: str) -> str:
    """How labels, aliases and release names are compared: lower case,
    apostrophes dropped, every other run of punctuation or spaces one space.
    "Director's.Cut" and "directors cut" are the same."""
    text = re.sub(r"['\u2019]", "", text.lower())
    return re.sub(r"[^a-z0-9+]+", " ", text).strip()


class ValueDef(BaseModel):
    """One value of an attribute or a qualifier. The default parser finds it in
    a release name by its label or an alias, as whole words (no regex: a
    manager's spelling can't misfire or stall matching)."""

    key: str = Field(pattern=SLUG)
    label: str = Field(min_length=1, max_length=40)
    # Release-name spellings the default parser matches, besides the label.
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)
    # Attribute values only: other values of the same attribute this one also
    # is ("Dolby Vision" carries "HDR10", its base layer). When evidence names
    # several values and one is carried by all the others, matching reads that
    # one (`enc0re.matching.match.project_evidence`).
    carries: list[str] = Field(default_factory=list, max_length=31)

    @model_validator(mode="after")
    def _check(self) -> ValueDef:
        cleaned = []
        for alias in self.aliases:
            alias = alias.strip()
            if not alias or len(alias) > 60 or not alias_words(alias):
                raise ValueError(f"aliases of {self.key!r} must have 1 to 60 characters")
            if alias not in cleaned:
                cleaned.append(alias)
        self.aliases = cleaned
        self.carries = list(dict.fromkeys(self.carries))
        return self

    def spellings(self) -> set[str]:
        return {alias_words(a) for a in [self.label, *self.aliases]} - {""}


# Qualifier values and attribute values are the same shape.
QualifierValueDef = ValueDef


def _check_values(kind: str, key: str, values: list[ValueDef]) -> None:
    keys = [v.key for v in values]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{kind} {key!r} has duplicate values")
    owner: dict[str, str] = {}
    for value in values:
        for spelling in value.spellings():
            if owner.setdefault(spelling, value.key) != value.key:
                raise ValueError(f"{spelling!r} names both {owner[spelling]!r} and {value.key!r}")


def carried(values: Sequence[ValueDef]) -> dict[str, set[str]]:
    """Every value key -> the keys it carries, directly or through another value."""
    direct = {v.key: set(v.carries) for v in values}
    out: dict[str, set[str]] = {}

    def walk(key: str, path: tuple[str, ...]) -> set[str]:
        if key in out:
            return out[key]
        if key in path:
            raise ValueError(f"{key!r} carries itself through {' -> '.join(path)}")
        found = set()
        for c in direct.get(key, ()):
            found |= {c, *walk(c, (*path, key))}
        out[key] = found
        return found

    for key in direct:
        walk(key, ())
    return out


class AttributeDef(BaseModel):
    key: str = Field(pattern=SLUG)
    label: str = Field(min_length=1, max_length=40)
    values: list[ValueDef] = Field(min_length=1, max_length=32)
    # Used when re-keying from an older profile that lacked this attribute, and
    # by matching when a release name names no value.
    default: str | None = None

    @model_validator(mode="after")
    def _check(self) -> AttributeDef:
        _check_values("attribute", self.key, self.values)
        keys = {v.key for v in self.values}
        for value in self.values:
            for c in value.carries:
                if c == value.key or c not in keys:
                    raise ValueError(
                        f"{value.key!r} can only carry other values of {self.key!r}, not {c!r}"
                    )
        carried(self.values)  # no cycles
        if self.default is not None and self.default not in {v.key for v in self.values}:
            raise ValueError(f"default of {self.key!r} must be one of its values")
        return self


class QualifierDef(BaseModel):
    key: str = Field(pattern=SLUG)
    label: str = Field(min_length=1, max_length=40)
    values: list[ValueDef] = Field(min_length=1, max_length=MAX_QUALIFIER_VALUES)

    @model_validator(mode="after")
    def _check(self) -> QualifierDef:
        _check_values("qualifier", self.key, self.values)
        if any(v.carries for v in self.values):
            raise ValueError(f"values of qualifier {self.key!r} can't carry other values")
        return self


class ProfileDef(BaseModel):
    attributes: list[AttributeDef] = Field(min_length=1, max_length=MAX_ATTRIBUTES)
    # Each variant assigns exactly one value to every attribute.
    variants: list[dict[str, str]] = Field(min_length=1, max_length=MAX_VARIANTS)
    # Optional on any variant, never enumerated (docs/reference/decisions/0003-variant-qualifiers.md).
    qualifiers: list[QualifierDef] = Field(default_factory=list, max_length=MAX_QUALIFIERS)

    @model_validator(mode="after")
    def _check(self) -> ProfileDef:
        attrs = {a.key: {v.key for v in a.values} for a in self.attributes}
        if len(attrs) != len(self.attributes):
            raise ValueError("duplicate attribute keys")
        qualifier_keys = [q.key for q in self.qualifiers]
        if len(set(qualifier_keys)) != len(qualifier_keys):
            raise ValueError("duplicate qualifier keys")
        if clash := set(qualifier_keys) & set(attrs):
            raise ValueError(f"{sorted(clash)[0]!r} is both an attribute and a qualifier")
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


def with_qualifiers(key: str, qualifiers: dict[str, str | None]) -> str:
    """A base variant's key with qualifier values added (None or "" adds nothing)."""
    assignment = parse_key(key)
    for attr, value in qualifiers.items():
        if value:
            if attr in assignment:
                raise ValueError(f"{attr!r} is already part of {key!r}")
            assignment[attr] = value
    return variant_key(assignment)


# The preset lists a manager can add in Settings → Variants: guessit's
# editions plus Open Matte. Keys `cut` and `extra` are the contract's evidence
# fields of the same name (docs/reference/contracts/release-source.md).
def _v(key: str, label: str, *aliases: str) -> QualifierValueDef:
    return QualifierValueDef(key=key, label=label, aliases=list(aliases))


QUALIFIER_PRESETS = [
    QualifierDef(
        key="cut",
        label="Cut",
        values=[
            _v("theatrical", "Theatrical", "Theatrical Cut", "Theatrical Edition"),
            _v("extended", "Extended", "Extended Cut", "Extended Edition"),
            _v("directors", "Director's Cut", "Directors Edition", "Director's Edition"),
            _v("directors-definitive", "Director's Definitive Cut"),
            _v("alternative", "Alternative Cut", "Alternate Cut"),
            _v("unrated", "Unrated"),
            _v("uncut", "Uncut"),
            _v("uncensored", "Uncensored"),
            _v("ultimate", "Ultimate Edition", "Ultimate Cut"),
            _v("special", "Special Edition"),
            _v("collectors", "Collector's Edition", "Collector Edition"),
            _v("deluxe", "Deluxe Edition"),
            _v("limited", "Limited Edition"),
            _v("criterion", "Criterion", "Criterion Collection"),
            _v("festival", "Festival Cut", "Festival Edition"),
            _v("fan", "Fan Edit", "Fan Edition"),
        ],
    ),
    QualifierDef(
        key="extra",
        label="Extra",
        values=[
            _v("imax", "IMAX", "IMAX Edition"),
            _v("open-matte", "Open Matte"),
            _v("remastered", "Remastered", "Remaster"),
            _v("restored", "Restored"),
        ],
    ),
]


# Attributes a manager can add with one click. The keys and value keys are the
# ones the default parser reports (enc0re.matching.parser: RES, DR), so releases
# match without aliases. A name with no HDR token is "sdr" through the default.
ATTRIBUTE_PRESETS = [
    AttributeDef(
        key="res",
        label="Resolution",
        values=[
            ValueDef(key="720p", label="720p"),
            ValueDef(key="1080p", label="1080p"),
            ValueDef(key="2160p", label="2160p"),
        ],
    ),
    AttributeDef(
        key="dr",
        label="Dynamic Range",
        values=[
            ValueDef(key="sdr", label="SDR"),
            ValueDef(key="hdr", label="HDR10"),
            ValueDef(key="hdr10plus", label="HDR10+", carries=["hdr"]),
            ValueDef(key="dv", label="Dolby Vision", carries=["hdr"]),
            ValueDef(key="hlg", label="HLG"),
        ],
        default="sdr",
    ),
]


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
class KeyPart:
    """One attribute or qualifier a variant key names, with the labels people see."""

    key: str
    label: str
    value: str
    value_label: str


@dataclass(frozen=True)
class Profile:
    version: int
    # With the custom values merged in (see `custom`).
    definition: ProfileDef
    variants: tuple[Variant, ...] = field(default=())
    # (qualifier key, value key) of the values members typed in. They live in
    # their own table, outside the stored profile versions.
    custom: frozenset[tuple[str, str]] = frozenset()

    @classmethod
    def build(
        cls,
        version: int,
        definition: ProfileDef,
        custom_values: Sequence[CustomQualifierValue] = (),
    ) -> Profile:
        definition, custom = merge_custom_values(definition, custom_values)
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
        return cls(version=version, definition=definition, variants=variants, custom=custom)

    def base_definition(self) -> ProfileDef:
        """The definition without the custom values: what a manager edits and saves."""
        if not self.custom:
            return self.definition
        return self.definition.model_copy(
            update={
                "qualifiers": [
                    q.model_copy(
                        update={
                            "values": [v for v in q.values if (q.key, v.key) not in self.custom]
                        }
                    )
                    for q in self.definition.qualifiers
                ]
            }
        )

    @property
    def keys(self) -> set[str]:
        """Base variants' keys (no qualifiers)."""
        return {v.key for v in self.variants}

    @property
    def qualifiers(self) -> dict[str, QualifierDef]:
        return {q.key: q for q in self.definition.qualifiers}

    def split(self, key: str) -> tuple[str, dict[str, str]] | None:
        """(base variant key, qualifier values), or None if the key doesn't fit."""
        try:
            assignment = parse_key(key)
        except ValueError:
            return None
        base_attrs = {a.key for a in self.definition.attributes}
        base = {k: v for k, v in assignment.items() if k in base_attrs}
        if len(base) != len(base_attrs) or variant_key(base) not in self.keys:
            return None
        qualifiers = {k: v for k, v in assignment.items() if k not in base_attrs}
        known = self.qualifiers
        for attr, value in qualifiers.items():
            if attr not in known or value not in {v.key for v in known[attr].values}:
                return None
        return variant_key(base), qualifiers

    def describe(self, key: str) -> tuple[list[KeyPart], list[KeyPart]]:
        """(attributes, qualifiers) a key names, each in the profile's order.

        A key that no longer fits the profile (a claim waiting in re-key review)
        is read as far as it parses: what the profile doesn't know is listed
        last among the attributes, with its raw key and value as labels. A key
        that doesn't parse gives two empty lists."""
        try:
            assignment = parse_key(key)
        except ValueError:
            return [], []

        def part(attr_key: str, label: str, values: Sequence[ValueDef]) -> KeyPart:
            value = assignment[attr_key]
            value_label = next((v.label for v in values if v.key == value), value)
            return KeyPart(attr_key, label, value, value_label)

        attributes = [
            part(a.key, a.label, a.values)
            for a in self.definition.attributes
            if a.key in assignment
        ]
        qualifiers = [
            part(q.key, q.label, q.values)
            for q in self.definition.qualifiers
            if q.key in assignment
        ]
        known = {p.key for p in attributes} | {p.key for p in qualifiers}
        attributes += [
            KeyPart(k, k, assignment[k], assignment[k]) for k in assignment if k not in known
        ]
        return attributes, qualifiers

    def claimable(self, key: str) -> bool:
        return self.split(key) is not None

    def label(self, key: str) -> str | None:
        """'2160p · DV · Director's Cut'; None for a key that doesn't fit."""
        parts = self.split(key)
        if parts is None:
            return None
        base, qualifiers = parts
        label = next(v.label for v in self.variants if v.key == base)
        for q in self.definition.qualifiers:
            if q.key in qualifiers:
                label += " · " + next(v.label for v in q.values if v.key == qualifiers[q.key])
        return label

    def label_or_key(self, key: str) -> str:
        return self.label(key) or key

    def project(self, key: str, *, keep: frozenset[str] | set[str] = frozenset()) -> str | None:
        """Map a key from any profile onto this one, or None if it does not fit.

        An old attribute this profile doesn't know is dropped (removing an
        attribute merges its variants), unless it is in `keep`: the old
        profile's qualifiers, which must survive or the claim goes to review.
        """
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
        known = self.qualifiers
        for attr, value in old.items():
            if attr in new:
                continue
            if attr in known:
                new[attr] = value  # checked by claimable() below
            elif attr in keep:
                return None
        candidate = variant_key(new)
        return candidate if self.claimable(candidate) else None


def merge_custom_values(
    definition: ProfileDef, rows: Sequence[CustomQualifierValue]
) -> tuple[ProfileDef, frozenset[tuple[str, str]]]:
    """The definition with members' custom values added to their qualifiers.

    A custom value is skipped when its qualifier is gone, or when the profile
    has since taken its key or one of its spellings (a manager added the value
    themselves). Claims on a skipped value fall into the existing review.
    """
    if not rows:
        return definition, frozenset()
    by_qualifier: dict[str, list[CustomQualifierValue]] = defaultdict(list)
    for row in rows:
        by_qualifier[row.qualifier_key].append(row)
    qualifiers, merged = [], set()
    for q in definition.qualifiers:
        taken_keys = {v.key for v in q.values}
        taken = {s for v in q.values for s in v.spellings()}
        added = []
        for row in sorted(by_qualifier.get(q.key, []), key=lambda r: r.id):
            value = ValueDef(key=row.value_key, label=row.label, aliases=list(row.aliases or []))
            if value.key in taken_keys or value.spellings() & taken:
                continue
            taken_keys.add(value.key)
            taken |= value.spellings()
            added.append(value)
            merged.add((q.key, value.key))
        # model_copy: the 64-value cap is the manager's; custom values have their own.
        qualifiers.append(q.model_copy(update={"values": [*q.values, *added]}) if added else q)
    return definition.model_copy(update={"qualifiers": qualifiers}), frozenset(merged)


def custom_values(db: Session) -> list[CustomQualifierValue]:
    return list(db.scalars(select(CustomQualifierValue).order_by(CustomQualifierValue.id)))


def current_profile(db: Session) -> Profile:
    row = db.scalar(select(VariantProfile).order_by(VariantProfile.version.desc()).limit(1))
    custom = custom_values(db)
    if row is None:  # migrations seed version 1; this only guards a broken install
        return Profile.build(0, DEFAULT_PROFILE, custom)
    return Profile.build(row.version, ProfileDef.model_validate(row.definition), custom)


class CustomValueError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def value_slug(label: str) -> str:
    """A value key from its label: "Redux (2024)" -> "redux-2024"."""
    words = alias_words(label).replace("+", "plus")
    return re.sub(r"[^a-z0-9]+", "-", words).strip("-")[:32].strip("-")


def add_custom_value(
    db: Session,
    qualifier_key: str,
    label: str,
    aliases: Sequence[str],
    user_id: int | None,
) -> tuple[ValueDef, bool]:
    """Add a value a member typed in to a qualifier. Returns (value, created).

    A label that already is a spelling of a value (custom or not) returns that
    value instead, so two members who type "Redux" share one. Matching finds the
    label and the aliases in release names like any value's.
    """
    profile = current_profile(db)
    qualifier = profile.qualifiers.get(qualifier_key)
    if qualifier is None:
        raise CustomValueError(404, "Unknown qualifier.")
    key = value_slug(label)
    if not key or not SLUG_RE.match(key):
        raise CustomValueError(422, "Use letters or digits in the name.")
    try:
        value = ValueDef(key=key, label=label.strip(), aliases=list(aliases))
    except ValueError:
        raise CustomValueError(422, "Use a name of 1 to 40 characters.") from None
    owners = {s: v for v in qualifier.values for s in v.spellings()}
    same = owners.get(alias_words(value.label))
    if same is not None:
        return same, False
    for spelling in value.spellings():
        if spelling in owners:
            raise CustomValueError(
                409, f"{spelling!r} is already a spelling of {owners[spelling].label!r}."
            )
    if any(v.key == key for v in qualifier.values):
        raise CustomValueError(409, "Pick a different name; that one is too close to another.")
    count = db.scalar(
        select(func.count()).where(CustomQualifierValue.qualifier_key == qualifier_key)
    )
    if (count or 0) >= MAX_CUSTOM_VALUES:
        raise CustomValueError(409, "This list has too many custom values. Ask a manager.")
    try:
        with db.begin_nested():
            db.add(
                CustomQualifierValue(
                    qualifier_key=qualifier_key,
                    value_key=key,
                    label=value.label,
                    aliases=value.aliases,
                    created_by_id=user_id,
                )
            )
    except IntegrityError:  # another member added the same key a moment ago
        raise CustomValueError(409, "Pick a different name; that one is too close.") from None
    return value, True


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
    new = Profile.build(current.version + 1, definition, custom_values(db))
    change = ProfileChange(version=new.version)

    claims = db.execute(
        select(Claim.id, Claim.media_type, Claim.tmdb_id, Claim.season_number, Claim.variant_key)
        .where(Claim.state == "active")
        .order_by(Claim.id)
    ).all()

    targets: dict[int, str] = {}
    by_unit: dict[tuple, list[int]] = defaultdict(list)
    keep = frozenset(current.qualifiers)
    for c in claims:
        proposed = new.project(c.variant_key, keep=keep)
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
        proposed = new.project(r.variant_key, keep=keep)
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
        if not profile.claimable(key):
            proposed = profile.project(key)
            out.append(
                ReviewItem(cid, key, "collision" if proposed else "not_in_profile", proposed)
            )
    return out
