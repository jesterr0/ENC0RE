"""Claim creation, eligibility, editing, cancellation, and deletion.

`check_work()` is the one eligibility calculation. The claim form shows its
result and `create_claim()` enforces it (PROJECT_PLAN.md: "Use the same
eligibility calculation when displaying and accepting a claim").

Concurrency:
- Claim creation takes the variant-profile lock shared, so a profile change
  never interleaves with an insert (enc0re.variants.PROFILE_LOCK_ID).
- The member's app_user row is locked FOR UPDATE while counting active claims,
  so parallel requests from one member cannot exceed the limit.
- Uniqueness comes from the partial unique index uq_claim_active_work. The
  insert runs in a savepoint; a unique violation becomes a 409 naming the owner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from psycopg.errors import UniqueViolation
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from enc0re.blocks import covering
from enc0re.event_types import CLAIM_CANCELED, CLAIM_CREATED, CLAIM_EXPIRED, CLAIM_RENEWED
from enc0re.inbox import send_notice
from enc0re.models import (
    CatalogSeason,
    CatalogTitle,
    Claim,
    ClaimEvent,
    ContributionEntry,
    Release,
    User,
)
from enc0re.outbox import publish, username
from enc0re.releases import counts as release_counts
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes, get_setting
from enc0re.variants import PROFILE_LOCK_ID, current_profile

ACTIVE_WORK_INDEX = "uq_claim_active_work"
# A season number is the release's own numbering (decision 0002), so any number
# in the release-source contract's range can be claimed; one TMDB doesn't list
# needs the member's confirmation.
MAX_SEASON = 9999


class ClaimError(Exception):
    """A rule stopped the request. `code` is stable; the frontend switches on it."""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


@dataclass(frozen=True)
class Work:
    """A unit of work. Movies have season_number None."""

    media_type: str
    tmdb_id: int
    season_number: int | None
    variant_key: str

    def scope_filter(self, model):
        season = (
            model.season_number.is_(None)
            if self.season_number is None
            else model.season_number == self.season_number
        )
        return (
            model.media_type == self.media_type,
            model.tmdb_id == self.tmdb_id,
            season,
            model.variant_key == self.variant_key,
        )


@dataclass
class ExistingRelease:
    id: int
    title: str
    first_seen_at: datetime


@dataclass
class Eligibility:
    title: str
    variant_label: str
    owner: str | None = None
    owner_since: datetime | None = None
    releases: list[ExistingRelease] = field(default_factory=list)
    release_rule: str = "warn"
    active_claims: int = 0
    claim_limit: int | None = None
    # Seasons only: the season numbers TMDB lists, and whether it lists this one.
    listed_seasons: list[int] | None = None
    season_listed: bool = True
    # A manager's block on the title or season (docs/scope/blocked-titles.md).
    block_reason: str | None = None

    @property
    def blocked_reason(self) -> ClaimError | None:
        """The first rule that stops a claim, ignoring the warn-only release rule."""
        if self.block_reason is not None:
            return ClaimError(409, "title_blocked", self.block_reason)
        if self.owner is not None:
            return ClaimError(
                409,
                "taken",
                f"{self.owner} already claimed this.",
                owner=self.owner,
                owner_since=self.owner_since.isoformat() if self.owner_since else None,
            )
        if self.claim_limit is not None and self.active_claims >= self.claim_limit:
            return ClaimError(
                409,
                "limit_reached",
                f"You already have {self.active_claims} active claims, the group's limit.",
                limit=self.claim_limit,
            )
        if self.releases and self.release_rule == "block":
            return ClaimError(
                409,
                "release_exists",
                "A release of this variant already exists.",
                releases=len(self.releases),
            )
        return None

    @property
    def needs_confirmation(self) -> bool:
        return bool(self.releases) and self.release_rule == "warn"

    def unlisted_message(self, season_number: int | None) -> str | None:
        """The confirmation for a season TMDB doesn't list; None when it does."""
        if self.season_listed or season_number is None:
            return None
        return (
            f"{describe_seasons(self.listed_seasons or [])}. "
            f"Claim Season {season_number} anyway? Releases may number seasons differently."
        )


def describe_seasons(numbers: list[int]) -> str:
    """'TMDB lists seasons 1–3, 5' (specials left out)."""
    regular = sorted(n for n in numbers if n > 0)
    if not regular:
        return "TMDB lists no seasons for this series"
    runs: list[list[int]] = []
    for n in regular:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    text_runs = ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in runs)
    return f"TMDB lists season{'s' if len(regular) > 1 else ''} {text_runs}"


def _validate(db: Session, work: Work) -> tuple[str, str, list[int] | None]:
    """Check scope, variant, and catalog identity.

    Returns (title, variant label, TMDB's season numbers for a season claim). The
    series must be in the catalog; the season need not be (decision 0002).
    """
    scope = MEDIA_TYPE_SCOPE.get(work.media_type)
    if scope is None or (work.season_number is None) != (work.media_type == "movie"):
        raise ClaimError(422, "bad_scope", "Movies have no season; seasons need one.")
    if work.season_number is not None and not 0 <= work.season_number <= MAX_SEASON:
        raise ClaimError(422, "bad_scope", f"Season numbers run from 0 to {MAX_SEASON}.")
    if scope not in enabled_scopes(db):
        what = "movies" if scope == "movie" else "seasons"
        raise ClaimError(422, "scope_disabled", f"This group does not claim {what}.")

    label = current_profile(db).label(work.variant_key)
    if label is None:
        raise ClaimError(422, "unknown_variant", "That variant is not claimable.")

    title = db.scalar(
        select(CatalogTitle.title).where(
            CatalogTitle.media_type == work.media_type, CatalogTitle.tmdb_id == work.tmdb_id
        )
    )
    if title is None:
        raise ClaimError(404, "not_in_catalog", "That title is not in the catalog.")
    listed = None
    if work.season_number is not None:
        listed = list(
            db.scalars(
                select(CatalogSeason.season_number)
                .where(CatalogSeason.series_id == work.tmdb_id)
                .order_by(CatalogSeason.season_number)
            )
        )
    return title, label, listed


def check_work(db: Session, member: User, work: Work) -> Eligibility:
    title, label, listed = _validate(db, work)
    elig = Eligibility(title=title, variant_label=label, listed_seasons=listed)
    if listed is not None:
        elig.season_listed = work.season_number in listed
    if block := covering(db, work.media_type, work.tmdb_id, work.season_number):
        elig.block_reason = block.reason

    owner = db.execute(
        select(User.username, Claim.created_at)
        .join(User, User.id == Claim.member_id)
        .where(Claim.state == "active", *work.scope_filter(Claim))
    ).first()
    if owner:
        elig.owner, elig.owner_since = owner

    elig.releases = [
        ExistingRelease(r.id, r.title_snapshot, r.first_seen_at)
        for r in db.execute(
            select(Release.id, Release.title_snapshot, Release.first_seen_at)
            .where(*work.scope_filter(Release), release_counts())
            .order_by(Release.first_seen_at)
        )
    ]
    elig.release_rule = get_setting(db, "claims.existing_release_rule")
    elig.claim_limit = get_setting(db, "claims.active_limit")
    elig.active_claims = db.scalar(
        select(func.count())
        .select_from(Claim)
        .where(Claim.member_id == member.id, Claim.state == "active")
    )
    return elig


def create_claim(
    db: Session,
    member: User,
    work: Work,
    *,
    confirm: bool = False,
    confirm_unlisted: bool = False,
    notes: str | None = None,
) -> Claim:
    """Create a claim. `confirm` accepts an existing release (rule "warn");
    `confirm_unlisted` accepts a season number TMDB doesn't list; `notes` are
    the member's private notes."""
    db.execute(text("SELECT pg_advisory_xact_lock_shared(:id)"), {"id": PROFILE_LOCK_ID})
    # Serialises this member's claim attempts so the limit check holds.
    db.execute(select(User.id).where(User.id == member.id).with_for_update())

    elig = check_work(db, member, work)
    _enforce(elig, work, confirm=confirm, confirm_unlisted=confirm_unlisted)

    claim = Claim(
        member_id=member.id,
        media_type=work.media_type,
        tmdb_id=work.tmdb_id,
        season_number=work.season_number,
        variant_key=work.variant_key,
        profile_version=current_profile(db).version,
        title_snapshot=elig.title,
        expires_at=_new_expiry(db),
        notes=clean_notes(notes),
    )
    try:
        with db.begin_nested():
            db.add(claim)
    except IntegrityError as exc:
        if not _is_active_work_violation(exc):
            raise
        raise _taken(db, work) from None
    db.refresh(claim)
    _event(db, claim, "created", member.id)
    return claim


MAX_NOTES = 1000


def clean_notes(notes: str | None) -> str | None:
    if notes is None or not notes.strip():
        return None
    if len(notes) > MAX_NOTES:
        raise ClaimError(422, "notes_too_long", f"Notes have at most {MAX_NOTES:,} characters.")
    return notes.strip()


def _enforce(elig: Eligibility, work: Work, *, confirm: bool, confirm_unlisted: bool) -> None:
    """Raise the first rule that stops `work`, or a confirmation it still needs."""
    if (err := elig.blocked_reason) is not None:
        raise err
    if not elig.season_listed and not confirm_unlisted:
        raise ClaimError(
            409,
            "season_not_listed",
            elig.unlisted_message(work.season_number) or "",
            listed_seasons=elig.listed_seasons,
        )
    if elig.needs_confirmation and not confirm:
        raise ClaimError(
            409,
            "confirm_release",
            "A release of this variant already exists. Claim anyway?",
            releases=len(elig.releases),
        )


def _taken(db: Session, work: Work) -> ClaimError:
    """Another member's claim committed between the check and the write."""
    owner = db.execute(
        select(User.username, Claim.created_at)
        .join(User, User.id == Claim.member_id)
        .where(Claim.state == "active", *work.scope_filter(Claim))
    ).first()
    return ClaimError(
        409,
        "taken",
        f"{owner.username if owner else 'Someone'} already claimed this.",
        owner=owner.username if owner else None,
        owner_since=owner.created_at.isoformat() if owner else None,
    )


_KEEP = object()


def _scope_label(season_number: int | None, label: str) -> str:
    return label if season_number is None else f"Season {season_number} · {label}"


# ---------------------------------------------------------------- owner notices
# The owner hears in their inbox about any change to their claim they didn't
# make themselves: staff actions and the worker's reminder and expiry.


def describe_claim(db: Session, claim: Claim) -> str:
    """'The Movie · 1080p' or 'The Show · Season 2 · 2160p'."""
    label = current_profile(db).label_or_key(claim.variant_key)
    return f"{claim.title_snapshot} · {_scope_label(claim.season_number, label)}"


def _when(moment: datetime) -> str:
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def _with_reason(message: str, reason: str | None) -> str:
    return f"{message} Reason: {reason}" if reason else message


def notify_owner(
    db: Session, claim: Claim, actor: User | None, *, kind: str, title: str, message: str
) -> None:
    """Send the claim's owner a notice, unless the owner made the change."""
    if actor is not None and actor.id == claim.member_id:
        return
    send_notice(db, claim.member_id, kind=f"claims.{kind}", title=title, message=message)


def edit_claim(
    db: Session,
    claim_id: int,
    actor: User,
    *,
    season_number: int | None | object = _KEEP,
    variant_key: str | object = _KEEP,
    notes: str | None | object = _KEEP,
    confirm: bool = False,
    confirm_unlisted: bool = False,
) -> tuple[Claim, str | None]:
    """Change a claim's season, variant or notes; arguments left out keep theirs.

    The owner may change their own claim; a manager anyone's season and variant,
    but only the owner touches the private notes. The season and variant change
    only on an active claim, and the new unit of work must pass the same rules
    as a new claim, except the active-claim limit (it is the same claim).
    Returns the claim and a description of the change ("2160p → 2160p · DV"),
    None when only the notes changed.
    """
    db.execute(text("SELECT pg_advisory_xact_lock_shared(:id)"), {"id": PROFILE_LOCK_ID})
    claim = _locked_claim(db, claim_id)
    own = claim.member_id == actor.id
    if not own and not actor.is_staff:
        raise ClaimError(403, "forbidden", "Only the claim's owner or a manager can edit it.")
    if notes is not _KEEP:
        if not own:
            raise ClaimError(403, "forbidden", "Only the claim's owner can edit its notes.")
        claim.notes = clean_notes(notes)  # type: ignore[arg-type]

    season = claim.season_number if season_number is _KEEP else season_number
    key = claim.variant_key if variant_key is _KEEP else variant_key
    change = None
    if (season, key) != (claim.season_number, claim.variant_key):
        _require_active(claim)
        work = Work(claim.media_type, claim.tmdb_id, season, key)  # type: ignore[arg-type]
        owner = db.get(User, claim.member_id)
        assert owner is not None
        elig = check_work(db, owner, work)
        elig.claim_limit = None
        _enforce(elig, work, confirm=confirm, confirm_unlisted=confirm_unlisted)
        profile = current_profile(db)
        change = (
            f"{_scope_label(claim.season_number, profile.label_or_key(claim.variant_key))}"
            f" → {_scope_label(work.season_number, elig.variant_label)}"
        )
        try:
            with db.begin_nested():
                claim.season_number = work.season_number
                claim.variant_key = work.variant_key
                claim.profile_version = profile.version
                claim.clear_completion_request()
                db.flush()
        except IntegrityError as exc:
            if not _is_active_work_violation(exc):
                raise
            raise _taken(db, work) from None
    db.flush()
    db.refresh(claim)
    if change:
        _event(db, claim, "edited", actor.id, change)
        notify_owner(
            db,
            claim,
            actor,
            kind="edited",
            title="Claim changed",
            message=f"{actor.username} changed your claim on {claim.title_snapshot}: {change}.",
        )
    return claim, change


def delete_claim(db: Session, claim_id: int, actor: User) -> Claim:
    """Remove a claim and its history for good.

    The owner may delete their own claim unless it is completed (a completed
    claim is the group's record of a release and carries contribution points);
    staff can delete someone else's non-completed claim. Only Admins can
    delete a completed claim, which takes its points with it. Consumers hear
    of an active claim's deletion as a cancellation. Returns
    the deleted (detached) claim for the caller's audit entry.
    """
    claim = _locked_claim(db, claim_id)
    own = claim.member_id == actor.id
    if not own and not actor.is_staff:
        raise ClaimError(403, "forbidden", "Only the claim's owner or a manager can delete it.")
    if claim.state == "completed" and not actor.is_admin:
        if actor.is_staff:
            raise ClaimError(403, "forbidden", "Only an Admin can delete a completed claim.")
        raise ClaimError(
            409, "completed", "A completed claim stays in the history. Ask an Admin to remove it."
        )
    if claim.state == "active":
        publish(
            db,
            claim,
            CLAIM_CANCELED,
            cancellation={"actor": username(db, actor.id), "reason": "Claim deleted."},
        )
    message = f"{actor.username} deleted your {claim.state} claim on {describe_claim(db, claim)}."
    if claim.state == "completed":
        message += " Its contribution points were removed with it."
    notify_owner(db, claim, actor, kind="deleted", title="Claim deleted", message=message)
    db.execute(delete(ContributionEntry).where(ContributionEntry.claim_id == claim.id))
    db.delete(claim)
    db.flush()
    return claim


def _is_active_work_violation(exc: IntegrityError) -> bool:
    orig = exc.orig
    return isinstance(orig, UniqueViolation) and orig.diag.constraint_name == ACTIVE_WORK_INDEX


def _locked_claim(db: Session, claim_id: int) -> Claim:
    claim = db.scalar(
        select(Claim)
        .where(Claim.id == claim_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if claim is None:
        raise ClaimError(404, "not_found", "No such claim.")
    return claim


def _require_active(claim: Claim) -> None:
    if claim.state != "active":
        raise ClaimError(409, "not_active", f"This claim is already {claim.state}.")


def _clean(reason: str | None) -> str | None:
    return reason.strip() if reason and reason.strip() else None


def cancel_claim(db: Session, claim_id: int, actor: User, reason: str | None) -> Claim:
    claim = _locked_claim(db, claim_id)
    own = claim.member_id == actor.id
    if not own and not actor.is_staff:
        raise ClaimError(403, "forbidden", "Only the claim's owner or a manager can cancel it.")
    if not own and not (reason and reason.strip()):
        raise ClaimError(
            422, "reason_required", "Give a reason when cancelling someone else's claim."
        )
    _require_active(claim)
    claim.clear_completion_request()
    claim.state = "canceled"
    claim.closed_at = func.now()
    claim.closed_by_id = actor.id
    claim.close_reason = _clean(reason)
    db.flush()
    db.refresh(claim)
    _event(db, claim, "canceled", actor.id, claim.close_reason)
    notify_owner(
        db,
        claim,
        actor,
        kind="canceled",
        title="Claim canceled",
        message=_with_reason(
            f"{actor.username} canceled your claim on {describe_claim(db, claim)}.",
            claim.close_reason,
        ),
    )
    return claim


# ---------------------------------------------------------------- lifetime


def lifetime(db: Session) -> timedelta | None:
    days = get_setting(db, "claims.lifetime_days")
    return None if days is None else timedelta(days=days)


def clear_deadlines(db: Session) -> int:
    """Drop the deadline of every active claim, for a group whose claims stopped expiring.

    Returns how many claims had one. A shorter or longer lifetime leaves existing
    deadlines alone: it applies from each claim's next renewal.
    """
    ids = db.scalars(
        update(Claim)
        .where(Claim.state == "active", Claim.expires_at.is_not(None))
        .values(expires_at=None, reminded_at=None)
        .returning(Claim.id)
    ).all()
    return len(ids)


def _new_expiry(db: Session):
    """Expiry for a claim created or renewed now (a SQL expression), or None."""
    life = lifetime(db)
    return None if life is None else func.now() + life


def _event(
    db: Session, claim: Claim, kind: str, actor_id: int | None, reason: str | None = None
) -> None:
    """Record a claim transition in its history and, for consumers, in the outbox.

    `completed` is published by enc0re.matching.complete, which adds the release.
    """
    db.add(
        ClaimEvent(
            claim_id=claim.id,
            kind=kind,
            actor_id=actor_id,
            reason=reason,
            expires_at=claim.expires_at,
        )
    )
    db.flush()
    actor = username(db, actor_id)
    if kind == "created":
        publish(db, claim, CLAIM_CREATED)
    elif kind == "canceled":
        publish(db, claim, CLAIM_CANCELED, cancellation={"actor": actor, "reason": reason})
    elif kind in ("renewed", "extended"):
        publish(
            db,
            claim,
            CLAIM_RENEWED,
            renewal={"mode": kind, "actor": actor, "reason": reason},
        )


def renew_claim(db: Session, claim_id: int, actor: User) -> Claim:
    """The owner restarts the claim's lifetime from now."""
    claim = _locked_claim(db, claim_id)
    if claim.member_id != actor.id:
        raise ClaimError(403, "forbidden", "Only the claim's owner can renew it.")
    _require_active(claim)
    expiry = _new_expiry(db)
    if expiry is None:
        raise ClaimError(409, "no_lifetime", "Claims in this group do not expire.")
    claim.renewed_at = func.now()
    claim.expires_at = expiry
    claim.reminded_at = None
    db.flush()
    db.refresh(claim)
    _event(db, claim, "renewed", actor.id)
    return claim


def extend_claim(db: Session, claim_id: int, actor: User, days: int, reason: str | None) -> Claim:
    """A manager pushes an expiring claim's deadline out, with a reason."""
    if not actor.is_staff:
        raise ClaimError(403, "forbidden", "Only a manager can extend a claim.")
    if not _clean(reason):
        raise ClaimError(422, "reason_required", "Give a reason for the extension.")
    claim = _locked_claim(db, claim_id)
    _require_active(claim)
    if claim.expires_at is None:
        raise ClaimError(409, "no_expiry", "This claim does not expire.")
    # Extend from the later of the current deadline and now.
    claim.expires_at = func.greatest(Claim.expires_at, func.now()) + timedelta(days=days)
    claim.reminded_at = None
    db.flush()
    db.refresh(claim)
    _event(db, claim, "extended", actor.id, _clean(reason))
    assert claim.expires_at is not None
    notify_owner(
        db,
        claim,
        actor,
        kind="extended",
        title="Claim extended",
        message=_with_reason(
            f"{actor.username} extended your claim on {describe_claim(db, claim)}"
            f" to {_when(claim.expires_at)}.",
            _clean(reason),
        ),
    )
    return claim


def expire_due_claims(db: Session) -> list[int]:
    """Expire active claims past their deadline. Returns their IDs.

    One UPDATE: a concurrent renew or cancel holds the row lock, and PostgreSQL
    re-checks the WHERE clause after it commits, so a renewed claim is skipped.
    """
    ids = list(
        db.scalars(
            update(Claim)
            .where(Claim.state == "active", Claim.expires_at <= func.now())
            .values(
                state="expired",
                completion_requested_at=None,
                completion_request_reason=None,
                completion_request_url=None,
                closed_at=func.now(),
                closed_by_id=None,
                close_reason="Not renewed before its expiry date.",
            )
            .returning(Claim.id)
        )
    )
    if ids:
        db.execute(
            insert(ClaimEvent).from_select(
                ["claim_id", "kind", "expires_at"],
                select(Claim.id, text("'expired'"), Claim.expires_at).where(Claim.id.in_(ids)),
            )
        )
        expired = db.scalars(
            select(Claim)
            .where(Claim.id.in_(ids))
            .order_by(Claim.id)
            .execution_options(populate_existing=True)
        )
        for claim in expired:
            publish(db, claim, CLAIM_EXPIRED)
            notify_owner(
                db,
                claim,
                None,
                kind="expired",
                title="Claim expired",
                message=(
                    f"Your claim on {describe_claim(db, claim)} expired because it wasn't"
                    " renewed in time. It is open for anyone to claim again."
                ),
            )
    return ids


def remind_expiring_claims(db: Session) -> list[int]:
    """Remind owners of active claims entering the reminder window. Returns their IDs.

    Once per deadline: `reminded_at` marks the claim, and renewing or extending
    clears it. Like expiry, one UPDATE, so a concurrent renewal is re-checked
    after it commits. A reminder window of 0 days sends none.
    """
    days = get_setting(db, "claims.reminder_days")
    if not days:
        return []
    claims = list(
        db.scalars(
            update(Claim)
            .where(
                Claim.state == "active",
                Claim.reminded_at.is_(None),
                Claim.expires_at > func.now(),
                Claim.expires_at <= func.now() + timedelta(days=days),
            )
            .values(reminded_at=func.now())
            .returning(Claim)
            .execution_options(populate_existing=True)
        )
    )
    for claim in sorted(claims, key=lambda c: c.id):
        assert claim.expires_at is not None
        notify_owner(
            db,
            claim,
            None,
            kind="expiring",
            title="Claim expiring soon",
            message=(
                f"Your claim on {describe_claim(db, claim)} expires {_when(claim.expires_at)}."
                " Renew it on My claims to keep it."
            ),
        )
    return [c.id for c in claims]
