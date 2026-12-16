"""Matching: what does one sighting mean? (PROJECT_PLAN.md, "Matching behavior")

`decide()` is read-only. It runs the checks in a fixed order and returns a
Decision; enc0re.matching.apply records it (release, completion). Checks:

1. group identity   evidence group in `matching.group_tags`
2. media identity   TMDb ID, else IMDb ID through the catalog; disagreement -> review
3. scope            an episode never completes a season; several seasons -> review
4. variant          evidence projected onto the current profile; several fits -> review.
                    Qualifiers (cut, extra) must match exactly: none in the
                    name means none; two values of one qualifier -> review
5. release          the normalized name identifies the release; another unit -> review
6. trust            a review-mode source (not confirmed by a manager) -> review;
                    its release counts only once a manager confirms the sighting
7. completion       active claim, published after creation + tolerance;
                    inside the tolerance window around creation -> review

Outcomes: `matched` (with reason `completed`, `no_active_claim`,
`predates_claim`, or `observed_only`), `unresolved` (review), `ignored`.

An observe-mode source never completes a claim and never asks for review:
what would have gone to review is `ignored` with the same reason, and what
would have completed a claim (or waited on the tolerance window) is recorded
as the release only (`observed_only`).
"""

from __future__ import annotations

import dataclasses
import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from enc0re.matching.parser import Evidence, evidence_for
from enc0re.models import CatalogTitle, Claim, Release, ReleaseSource, Sighting
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes, get_setting
from enc0re.variants import (
    AttributeDef,
    Profile,
    carried,
    current_profile,
    parse_key,
    variant_key,
)

Status = Literal["matched", "unresolved", "ignored"]
Mode = Literal["trusted", "review", "observe"]

# Every reason code, with the text managers see. Codes are stable (API, events).
REASONS: dict[str, str] = {
    # matched
    "completed": "Completed the active claim.",
    "no_active_claim": "Recorded the release; nobody had claimed it.",
    "predates_claim": "Recorded the release; it was published before the claim.",
    "claim_closed": "Recorded the release; the claim was closed before it could complete.",
    "observed_only": "Recorded the release; the source only observes, so the claim stays open.",
    # unresolved (review)
    "group_tags_unset": "The group's release tags are not set (Settings → Releases → Release matching).",
    "no_group": "The release name has no group tag.",
    "no_external_ids": "The source sent no TMDb or IMDb ID.",
    "unknown_title": "The IMDb ID is not in the catalog.",
    "conflicting_ids": "The TMDb and IMDb IDs point at different titles.",
    "unknown_scope": "Can't tell whether this is a season pack or an episode.",
    "scope_conflict": "The scope doesn't fit the title's media type.",
    "multi_season": "The release covers several seasons.",
    "missing_evidence": "The release doesn't say which variant it is.",
    "ambiguous_variant": "Several claimable variants fit this release.",
    "stale_resolution": "A manager resolved this release to a value the variant profile no longer has.",
    "release_conflict": "A release with this name was already matched to other work.",
    "tolerance_window": "Published too close to the claim's creation to be sure.",
    "untrusted_source": "Seen on a source in review mode. Confirm it to record the release.",
    "error": "Matching failed repeatedly; see the error.",
    # ignored
    "not_our_group": "Released by another group.",
    "episode": "A single episode never completes a season.",
    "scope_disabled": "The group doesn't claim this scope.",
    "variant_not_claimable": "Not a claimable variant.",
    # set by a withdrawal (enc0re.ingest.withdraw), never by matching
    "withdrawn": "The source withdrew this item before it was matched.",
}


@dataclass(frozen=True)
class Unit:
    media_type: str
    tmdb_id: int
    season_number: int | None
    variant_key: str


@dataclass
class Facts:
    """What matching needs from a sighting and its source."""

    raw_name: str
    published_at: datetime
    evidence: dict[str, Any] = field(default_factory=dict)
    external_ids: dict[str, Any] = field(default_factory=dict)
    # The source's mode (enc0re.models.SOURCE_MODES); a sighting a manager
    # confirmed is matched as `trusted`.
    mode: Mode = "review"
    # A manager's resolution in review (Sighting.resolved_evidence): wins over
    # the parser, the adapter and the external IDs. Keys, each optional:
    # "attributes" (attribute or qualifier key -> value key, None: no value of
    # that qualifier), "title" ({"media_type", "tmdb_id"}), "season" (int).
    resolved: dict[str, Any] | None = None


@dataclass
class Decision:
    status: Status
    reason: str
    evidence: Evidence
    detail: str | None = None
    unit: Unit | None = None
    title: str | None = None
    name_key: str | None = None
    release_id: int | None = None  # existing release with this name
    # The existing release was matched to other work and nothing holds it
    # there: recording moves it to `unit` (a re-match after a parser fix).
    move_release: bool = False
    claim_id: int | None = None  # the claim to complete

    @property
    def complete(self) -> bool:
        return self.reason == "completed"

    @property
    def message(self) -> str:
        text = REASONS[self.reason]
        return f"{text} {self.detail}" if self.detail else text


# ---------------------------------------------------------------- helpers

_EXTENSION = re.compile(r"\.(mkv|mp4|avi|m2ts|ts|iso|nzb|torrent)$", re.I)
_TRAILING_TAG = re.compile(r"\s*\[[^\]]*\]\s*$")
_SEPARATORS = re.compile(r"[\s._]+")


def name_key(raw_name: str) -> str:
    """Normalized release name: how sightings from different sources find one release."""
    name = _EXTENSION.sub("", raw_name.strip())
    while _TRAILING_TAG.search(name):
        name = _TRAILING_TAG.sub("", name)
    return _SEPARATORS.sub(".", name).strip(".").lower()


def group_tags(db: Session) -> set[str]:
    return {t.strip().lower() for t in get_setting(db, "matching.group_tags") if t.strip()}


def tolerance(db: Session) -> timedelta:
    return timedelta(hours=float(get_setting(db, "matching.tolerance_hours")))


def _base_value(attr: AttributeDef, values: set[str]) -> set[str]:
    """Several values, one carried by all the others ("dv or hdr10", and a DV
    file has an HDR10 base layer): that one, the value true of the release
    whichever it is. Otherwise the values unchanged (ambiguous)."""
    if len(values) < 2:
        return values
    carried_by = carried(attr.values)
    base = [b for b in values if all(b in carried_by.get(c, ()) for c in values if c != b)]
    return {base[0]} if base else values


def project_evidence(
    profile: Profile, evidence: Evidence, *, layered: bool = True
) -> tuple[str, list[str], str | None]:
    """Fit evidence onto the profile.

    Returns (outcome, variant keys, missing attribute) where outcome is "ok"
    (exactly one key), "ambiguous" (up to 64 examples), "none", or "missing".
    """
    choices = {}
    for attr in profile.definition.attributes:
        values = evidence.attributes.get(attr.key)
        if not values:
            if attr.default is None:
                return "missing", [], attr.label
            values = [attr.default]
        choices[attr.key] = _base_value(attr, set(values)) if layered else set(values)
    fits = sorted(
        variant.key
        for variant in profile.variants
        if all(value in choices[key] for key, value in variant.assignment.items())
    )
    if not fits:
        return "none", [], None
    # Qualifiers: no value means none; a value the profile lacks fits nothing.
    extra = []
    for q in profile.definition.qualifiers:
        values = evidence.attributes.get(q.key)
        if not values:
            continue
        known = {v.key for v in q.values}
        if any(v not in known for v in values):
            return "none", [], None
        extra.append([(q.key, v) for v in sorted(set(values))])
    if extra:
        combinations = (
            variant_key({**parse_key(base), **dict(combo)})
            for base in fits
            for combo in itertools.product(*extra)
        )
        fits = sorted(itertools.islice(combinations, 64))
    return ("ok" if len(fits) == 1 else "ambiguous"), fits, None


def _identity(db: Session, ids: dict[str, Any]) -> tuple[str | None, str | None, int | None]:
    """(error reason, media_type, tmdb_id)."""
    tmdb = ids.get("tmdb")
    imdb = ids.get("imdb")
    by_imdb = None
    if imdb:
        by_imdb = db.execute(
            select(CatalogTitle.media_type, CatalogTitle.tmdb_id)
            .where(CatalogTitle.imdb_id == imdb)
            .order_by(CatalogTitle.media_type, CatalogTitle.tmdb_id)
        ).all()
    if tmdb:
        media_type, tmdb_id = tmdb["media_type"], int(tmdb["id"])
        if by_imdb and (media_type, tmdb_id) not in {tuple(r) for r in by_imdb}:
            return "conflicting_ids", None, None
        return None, media_type, tmdb_id
    if imdb:
        if not by_imdb:
            return "unknown_title", None, None
        if len(by_imdb) > 1:
            return "conflicting_ids", None, None
        return None, by_imdb[0].media_type, by_imdb[0].tmdb_id
    return "no_external_ids", None, None


def _title(db: Session, media_type: str, tmdb_id: int) -> str | None:
    return db.scalar(
        select(CatalogTitle.title).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    )


def _titles(db: Session, media_type: str, tmdb_id: int) -> list[str]:
    row = db.execute(
        select(CatalogTitle.title, CatalogTitle.original_title).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    ).first()
    return [t for t in (row or ()) if t]


def _release_settled(db: Session, release_id: int, mode: Mode) -> bool:
    """Whether a release must stay on its work: a claim was completed with it,
    or a sighting that isn't waiting for matching holds it. Releases come only
    from sightings, so one whose sightings are all queued again (`enc0re
    reparse` after a parser fix), or that none holds any more, can move.

    Observe-mode sightings don't hold a release against a trusted or review
    source: an observe tracker with wrong IDs may record a name first, and the
    trusted source's reading of it wins."""
    if db.scalar(select(exists().where(Claim.completed_release_id == release_id))):
        return True
    holders = select(Sighting.id).where(
        Sighting.release_id == release_id, Sighting.match_status != "pending"
    )
    if mode != "observe":
        holders = holders.where(
            ~exists().where(
                ReleaseSource.id == Sighting.source_id,
                ReleaseSource.mode == "observe",
                Sighting.confirmed_at.is_(None),
            )
        )
    return bool(db.scalar(select(exists(holders))))


# ---------------------------------------------------------------- decide


def decide(db: Session, facts: Facts, *, profile: Profile | None = None) -> Decision:
    decision = _decide(db, facts, profile)
    if facts.mode == "observe" and decision.status == "unresolved":
        # An observe-only source never fills the review queue.
        decision.status = "ignored"
        decision.claim_id = None
    return decision


def read_name(
    profile: Profile, raw_name: str, adapter: dict[str, Any] | None, titles: Sequence[str] = ()
) -> Evidence:
    """The evidence for a name, read with the profile's spellings."""
    d = profile.definition
    return evidence_for(raw_name, adapter, d.qualifiers, titles, d.attributes)


def resolve(evidence: Evidence, resolved: dict[str, Any] | None) -> Evidence:
    """Evidence with a manager's resolution applied (`Facts.resolved`)."""
    if not resolved:
        return evidence
    attributes = {k: list(v) for k, v in evidence.attributes.items()}
    for key, value in (resolved.get("attributes") or {}).items():
        if value is None:
            attributes.pop(key, None)
        else:
            attributes[key] = [value]
    out = dataclasses.replace(evidence, attributes=attributes)
    title = resolved.get("title")
    if title and title["media_type"] == "movie":
        out.scope, out.season, out.episode = "movie", None, None
    elif resolved.get("season") is not None:
        out.scope, out.season, out.episode = "season", resolved["season"], None
    return out


def _prefer(db: Session, unit: Unit, keys: list[str], existing: tuple | None) -> str:
    """The variant for a release the profile's layers read as `unit` but whose
    evidence also fits `keys` (a DV file named "HDR"). The release is all of
    them, so: the variant a release of this name already has, else the one
    an active claim waits for (exactly one), else the carried value."""
    same_work = (unit.media_type, unit.tmdb_id, unit.season_number)
    if existing and existing[1:4] == same_work and existing[4] in keys:
        return existing[4]
    claimed = db.scalars(
        select(Claim.variant_key).where(
            Claim.state == "active",
            Claim.media_type == unit.media_type,
            Claim.tmdb_id == unit.tmdb_id,
            Claim.season_number.is_(None)
            if unit.season_number is None
            else Claim.season_number == unit.season_number,
            Claim.variant_key.in_(keys),
        )
    ).all()
    return claimed[0] if len(claimed) == 1 else unit.variant_key


def stale_resolution(profile: Profile, resolved: dict[str, Any] | None) -> str | None:
    """The first resolved value the profile no longer has, as "Label: value"."""
    d = profile.definition
    owners = {o.key: o for o in [*d.attributes, *d.qualifiers]}
    for key, value in ((resolved or {}).get("attributes") or {}).items():
        owner = owners.get(key)
        if owner is None:
            return f"{key}: {value}"
        if value is not None and value not in {v.key for v in owner.values}:
            return f"{owner.label}: {value}"
    return None


def _layer_order(profile: Profile, a: str, b: str) -> int:
    """1 when variant `a` carries `b` (a DV file is also HDR10), -1 when `b`
    carries `a`, 0 when they differ otherwise or are the same."""
    pa, pb = parse_key(a), parse_key(b)
    if a == b or pa.keys() != pb.keys():
        return 0
    attrs = {attr.key: attr for attr in profile.definition.attributes}
    order = set()
    for key in pa:
        if pa[key] == pb[key]:
            continue
        if key not in attrs:
            return 0  # qualifiers are never layered
        layers = carried(attrs[key].values)
        if pb[key] in layers.get(pa[key], ()):
            order.add(1)
        elif pa[key] in layers.get(pb[key], ()):
            order.add(-1)
        else:
            return 0
    return order.pop() if len(order) == 1 else 0


def _decide(db: Session, facts: Facts, profile: Profile | None) -> Decision:
    profile = profile or current_profile(db)
    evidence = resolve(read_name(profile, facts.raw_name, facts.evidence), facts.resolved)

    def out(status: Status, reason: str, **kw) -> Decision:
        return Decision(status=status, reason=reason, evidence=evidence, **kw)

    # 1. group identity
    tags = group_tags(db)
    if not tags:
        return out("unresolved", "group_tags_unset")
    if not evidence.group:
        if get_setting(db, "matching.untagged") == "ignore":
            return out("ignored", "no_group")
        return out("unresolved", "no_group")
    if evidence.group.lower() not in tags:
        return out("ignored", "not_our_group", detail=f"Group: {evidence.group}.")

    # 2. media identity
    title = (facts.resolved or {}).get("title")
    if title:
        media_type, tmdb_id = title["media_type"], int(title["tmdb_id"])
    else:
        problem, media_type, tmdb_id = _identity(db, facts.external_ids)
        if problem:
            return out("unresolved", problem)

    # Read the name again without its title, now that the catalog knows it:
    # words in a title ("Uncut", "Season") are not tags.
    if titles := _titles(db, media_type, tmdb_id):
        evidence = resolve(
            read_name(profile, facts.raw_name, facts.evidence, titles), facts.resolved
        )

    # 3. scope
    if media_type == "movie":
        if evidence.scope not in (None, "movie"):
            return out(
                "unresolved",
                "scope_conflict",
                detail=f"A movie, but the name says {evidence.scope}.",
            )
        season = None
    else:
        if evidence.scope == "episode":
            return out("ignored", "episode")
        if evidence.scope == "multi_season":
            return out("unresolved", "multi_season")
        if evidence.scope == "movie":
            return out(
                "unresolved", "scope_conflict", detail="A series, but the source says movie."
            )
        if evidence.scope is None or evidence.season is None:
            return out("unresolved", "unknown_scope")
        season = evidence.season
    if MEDIA_TYPE_SCOPE[media_type] not in enabled_scopes(db):
        return out("ignored", "scope_disabled")

    # 4. variant
    if stale := stale_resolution(profile, facts.resolved):
        return out("unresolved", "stale_resolution", detail=f"No longer in the profile: {stale}.")
    outcome, keys, missing = project_evidence(profile, evidence)
    if outcome == "missing":
        return out("unresolved", "missing_evidence", detail=f"Missing: {missing}.")
    if outcome == "none":
        return out("ignored", "variant_not_claimable")
    if outcome == "ambiguous":
        return out(
            "unresolved",
            "ambiguous_variant",
            detail="Could be: " + ", ".join(profile.label_or_key(k) for k in keys) + ".",
        )
    unit = Unit(media_type, tmdb_id, season, keys[0])

    # 5. release identity
    key = name_key(facts.raw_name)
    existing = db.execute(
        select(
            Release.id,
            Release.media_type,
            Release.tmdb_id,
            Release.season_number,
            Release.variant_key,
        ).where(Release.name_key == key)
    ).first()
    # Layers settled the variant; the evidence fits the carrying values too.
    wider, wider_keys, _ = project_evidence(profile, evidence, layered=False)
    if wider == "ambiguous" and unit.variant_key in wider_keys:
        unit = dataclasses.replace(
            unit, variant_key=_prefer(db, unit, wider_keys, tuple(existing) if existing else None)
        )
    move = False
    if existing and tuple(existing[1:4]) == (unit.media_type, unit.tmdb_id, unit.season_number):
        # The same file read at another layer: one sighting said "DV HDR10"
        # (recorded as HDR10), another says DV. A more specific reading moves
        # the release up unless a claim was completed with it; a less specific
        # one joins it.
        order = _layer_order(profile, unit.variant_key, existing[4])
        completed = order == 1 and db.scalar(
            select(exists().where(Claim.completed_release_id == existing[0]))
        )
        if order == -1 or completed:
            unit = dataclasses.replace(unit, variant_key=existing[4])
        elif order == 1:
            move = True
    if existing and Unit(*existing[1:]) != unit and not move:
        if _release_settled(db, existing[0], facts.mode):
            return out("unresolved", "release_conflict", unit=unit, name_key=key)
        move = True

    claim = db.execute(
        select(Claim.id, Claim.created_at, Claim.title_snapshot).where(
            Claim.state == "active",
            Claim.media_type == unit.media_type,
            Claim.tmdb_id == unit.tmdb_id,
            Claim.season_number.is_(None)
            if unit.season_number is None
            else Claim.season_number == unit.season_number,
            Claim.variant_key == unit.variant_key,
        )
    ).first()
    title = _title(db, media_type, tmdb_id) or (claim.title_snapshot if claim else None)
    found = {
        "unit": unit,
        "title": title,
        "name_key": key,
        "release_id": existing[0] if existing else None,
        "move_release": move,
    }

    # 6. trust
    if facts.mode == "review":
        return out("unresolved", "untrusted_source", claim_id=claim.id if claim else None, **found)

    # 7. completion
    if claim is None:
        return out("matched", "no_active_claim", **found)
    window = tolerance(db)
    if facts.published_at < claim.created_at - window:
        return out("matched", "predates_claim", **found)
    if facts.mode == "observe":
        return out("matched", "observed_only", claim_id=claim.id, **found)
    if facts.published_at <= claim.created_at + window:
        return out("unresolved", "tolerance_window", claim_id=claim.id, **found)
    return out("matched", "completed", claim_id=claim.id, **found)
