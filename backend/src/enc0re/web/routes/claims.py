"""Claim eligibility, creation, editing, cancellation, deletion, and the member's
active claims."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select, tuple_

from enc0re import activity
from enc0re.blocks import for_title
from enc0re.catalog.browse import series_seasons
from enc0re.claiming import (
    MAX_NOTES,
    MAX_SEASON,
    ClaimError,
    Work,
    _locked_claim,
    _require_active,
    cancel_claim,
    check_work,
    create_claim,
    delete_claim,
    edit_claim,
    extend_claim,
    renew_claim,
)
from enc0re.event_types import CLAIM_COMPLETED
from enc0re.models import (
    CatalogEpisodeGroupPart,
    CatalogGenre,
    CatalogTitle,
    CatalogTitleGenre,
    Claim,
    ClaimEvent,
    OutboxEvent,
    Release,
    ReleaseSource,
    Sighting,
    User,
)
from enc0re.releases import counts as release_counts
from enc0re.releases import seen_on_map
from enc0re.settings import get_setting
from enc0re.tracker_requests import RequestFilter, list_requests, open_for_work
from enc0re.variants import current_profile, with_qualifiers
from enc0re.web.deps import CurrentUser, Db, Manager
from enc0re.web.routes.requests import RequestOut

router = APIRouter(tags=["claims"])

MediaType = Literal["movie", "tv"]


def _full_key(variant_key: str, qualifiers: dict[str, str | None]) -> str:
    """The base variant plus the chosen qualifiers (decision 0003)."""
    try:
        return with_qualifiers(variant_key, qualifiers)
    except ValueError:
        raise ClaimError(422, "unknown_variant", "That variant is not claimable.") from None


class WorkIn(BaseModel):
    media_type: MediaType
    tmdb_id: int = Field(ge=1)
    season_number: int | None = Field(default=None, ge=0, le=MAX_SEASON)
    variant_key: str = Field(min_length=1, max_length=255)
    # Optional qualifier values by qualifier key, e.g. {"cut": "directors"}.
    qualifiers: dict[str, str | None] = Field(default_factory=dict, max_length=8)

    def work(self) -> Work:
        key = _full_key(self.variant_key, self.qualifiers)
        return Work(self.media_type, self.tmdb_id, self.season_number, key)


class ClaimIn(WorkIn):
    # Required when a release of the variant already exists and the rule is "warn".
    confirm: bool = False
    # Required for a season number TMDB doesn't list (decision 0002).
    confirm_unlisted: bool = False
    # The member's private notes; only they ever read them.
    notes: str | None = Field(default=None, max_length=MAX_NOTES)


class ClaimEditIn(BaseModel):
    """Fields left out keep their value. `variant_key` is the base variant;
    `qualifiers` go with it and are replaced as a whole when it is sent."""

    season_number: int | None = Field(default=None, ge=0, le=MAX_SEASON)
    variant_key: str | None = Field(default=None, min_length=1, max_length=255)
    qualifiers: dict[str, str | None] = Field(default_factory=dict, max_length=8)
    # The owner only; null or "" clears them.
    notes: str | None = Field(default=None, max_length=MAX_NOTES)
    confirm: bool = False
    confirm_unlisted: bool = False


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ExtendIn(BaseModel):
    days: int = Field(ge=1, le=365)
    reason: str = Field(min_length=1, max_length=500)


class ReleaseOut(BaseModel):
    id: int
    title: str
    first_seen_at: datetime


class RequestedOnOut(BaseModel):
    """An open tracker request this claim would answer."""

    source: str
    url: str | None
    reward_amount: float | None
    reward_unit: str | None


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
    # Seasons: TMDB's season numbers and whether it lists this one. When it
    # doesn't, POST /claims needs confirm_unlisted; unlisted_message asks for it.
    listed_seasons: list[int] | None
    season_listed: bool
    unlisted_message: str | None
    # Open tracker requests for this work and variant, highest reward first.
    requested_on: list[RequestedOnOut] = []


class CompletionOut(BaseModel):
    """What completed a claim: the release, the source, and when it was published."""

    mode: str
    release_id: int | None
    release_name: str | None
    source: str | None
    source_item_id: str | None
    published_at: datetime | None
    url: str | None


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
    completion: CompletionOut | None = None
    completion_request_pending: bool = False
    # The owner's private notes: only in answers to the owner.
    notes: str | None = None
    # The title's TMDB poster (a season shows its series'), when the catalog has one.
    poster_path: str | None = None


def claims_out(db: Db, claims: list[Claim], viewer: User | None = None) -> list[ClaimOut]:
    """Serialise claims, loading labels, usernames, and settings once. `viewer`
    sees the notes on their own claims."""
    profile = current_profile(db)
    user_ids = {c.member_id for c in claims}
    names = dict(db.execute(select(User.id, User.username).where(User.id.in_(user_ids))).all())
    reminder = timedelta(days=get_setting(db, "claims.reminder_days"))
    now = datetime.now(UTC)
    completions = _completions(db, [c for c in claims if c.completion_mode])
    posters = _posters(db, claims)
    return [
        ClaimOut(
            id=c.id,
            member=names.get(c.member_id, ""),
            media_type=c.media_type,
            tmdb_id=c.tmdb_id,
            season_number=c.season_number,
            variant_key=c.variant_key,
            variant_label=profile.label_or_key(c.variant_key),
            title=c.title_snapshot,
            state=c.state,
            created_at=c.created_at,
            renewed_at=c.renewed_at,
            expires_at=c.expires_at,
            expiring_soon=(
                c.state == "active" and c.expires_at is not None and c.expires_at - now <= reminder
            ),
            closed_at=c.closed_at,
            close_reason=c.close_reason,
            completion=completions.get(c.id),
            completion_request_pending=(
                viewer is not None
                and viewer.id == c.member_id
                and c.state == "active"
                and c.completion_requested_at is not None
            ),
            notes=c.notes if viewer is not None and viewer.id == c.member_id else None,
            poster_path=posters.get((c.media_type, c.tmdb_id)),
        )
        for c in claims
    ]


def _posters(db: Db, claims: list[Claim]) -> dict[tuple[str, int], str]:
    keys = {(c.media_type, c.tmdb_id) for c in claims}
    if not keys:
        return {}
    rows = db.execute(
        select(CatalogTitle.media_type, CatalogTitle.tmdb_id, CatalogTitle.poster_path).where(
            tuple_(CatalogTitle.media_type, CatalogTitle.tmdb_id).in_(keys),
            CatalogTitle.poster_path.is_not(None),
        )
    )
    return {(media_type, tmdb_id): path for media_type, tmdb_id, path in rows}


def _completions(db: Db, claims: list[Claim]) -> dict[int, CompletionOut]:
    if not claims:
        return {}
    rows = db.execute(
        select(
            Claim.id,
            Claim.completion_mode,
            Release.id.label("release_id"),
            Release.name,
            ReleaseSource.label,
            Sighting.source_item_id,
            Sighting.published_at,
            Sighting.url,
            OutboxEvent.payload["sighting"].label("snapshot"),
        )
        .outerjoin(Release, Release.id == Claim.completed_release_id)
        .outerjoin(Sighting, Sighting.id == Claim.completed_sighting_id)
        .outerjoin(ReleaseSource, ReleaseSource.id == Sighting.source_id)
        .outerjoin(
            OutboxEvent,
            (OutboxEvent.claim_id == Claim.id) & (OutboxEvent.type == CLAIM_COMPLETED),
        )
        .where(Claim.id.in_([c.id for c in claims]))
    ).all()
    return {
        r.id: CompletionOut(
            mode=r.completion_mode,
            release_id=r.release_id,
            release_name=r.name,
            source=r.label,
            source_item_id=r.source_item_id,
            published_at=(r.snapshot or {}).get("published_at", r.published_at),
            url=(r.snapshot or {}).get("url", r.url),
        )
        for r in rows
    }


def claim_out(db: Db, claim: Claim, viewer: User | None = None) -> ClaimOut:
    return claims_out(db, [claim], viewer)[0]


@router.get("/claims/check", response_model=EligibilityOut)
def check(
    db: Db,
    user: CurrentUser,
    media_type: MediaType,
    tmdb_id: int = Query(ge=1),
    variant_key: str = Query(min_length=1, max_length=255),
    season_number: int | None = Query(default=None, ge=0, le=MAX_SEASON),
    qualifier: list[str] = Query(default=[], max_length=8),
) -> EligibilityOut:
    """What the claim form shows. Uses the same calculation as POST /claims.

    `qualifier` is repeated, one `key=value` each (e.g. `qualifier=cut=directors`)."""
    chosen = dict(q.partition("=")[::2] for q in qualifier)
    key = _full_key(variant_key, chosen)
    elig = check_work(db, user, Work(media_type, tmdb_id, season_number, key))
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
        listed_seasons=elig.listed_seasons,
        season_listed=elig.season_listed,
        unlisted_message=elig.unlisted_message(season_number),
        requested_on=[
            RequestedOnOut(
                source=r.source_label,
                url=r.url,
                reward_amount=float(r.reward_amount) if r.reward_amount is not None else None,
                reward_unit=r.reward_unit,
            )
            for r in open_for_work(db, media_type, tmdb_id, season_number, key)
        ],
    )


@router.post("/claims", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
def claim(body: ClaimIn, db: Db, user: CurrentUser) -> ClaimOut:
    created = create_claim(
        db,
        user,
        body.work(),
        confirm=body.confirm,
        confirm_unlisted=body.confirm_unlisted,
        notes=body.notes,
    )
    db.commit()
    db.refresh(created)
    return claim_out(db, created, user)


@router.patch("/claims/{claim_id}", response_model=ClaimOut)
def edit(claim_id: int, body: ClaimEditIn, db: Db, user: CurrentUser) -> ClaimOut:
    """Change a claim's season, variant or private notes (owner; managers: season
    and variant of anyone's). Runs the same checks as a new claim."""
    sent = body.model_fields_set
    kwargs: dict = {}
    if "season_number" in sent:
        kwargs["season_number"] = body.season_number
    if body.variant_key is not None:
        kwargs["variant_key"] = _full_key(body.variant_key, body.qualifiers)
    if "notes" in sent:
        kwargs["notes"] = body.notes
    edited, change = edit_claim(
        db,
        claim_id,
        user,
        confirm=body.confirm,
        confirm_unlisted=body.confirm_unlisted,
        **kwargs,
    )
    if change and edited.member_id != user.id:
        activity.record(
            db,
            user,
            "claim.edited",
            activity.claim_target(edited),
            change=change,
            **activity.claim_details(db, edited),
        )
    db.commit()
    return claim_out(db, edited, user)


@router.delete("/claims/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(claim_id: int, db: Db, user: CurrentUser) -> None:
    """Remove an eligible claim and its history."""
    claim = db.get(Claim, claim_id)
    # Read before the row goes; the entry outlives it.
    target = activity.claim_target(claim) if claim else None
    details = activity.claim_details(db, claim) if claim else {}
    deleted = delete_claim(db, claim_id, user)
    if (deleted.member_id != user.id or deleted.state == "completed") and target:
        activity.record(db, user, "claim.deleted", target, state=deleted.state, **details)
    db.commit()


@router.post("/claims/{claim_id}/cancel", response_model=ClaimOut)
def cancel(claim_id: int, body: CancelIn, db: Db, user: CurrentUser) -> ClaimOut:
    canceled = cancel_claim(db, claim_id, user, body.reason)
    if canceled.member_id != user.id:  # a manager's action; owners' own cancels aren't logged
        activity.record(
            db,
            user,
            "claim.canceled",
            activity.claim_target(canceled),
            reason=body.reason,
            **activity.claim_details(db, canceled),
        )
    db.commit()
    return claim_out(db, canceled, user)


class CompletionRequestIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    release_url: HttpUrl | None = None


@router.post("/claims/{claim_id}/completion-request", status_code=status.HTTP_204_NO_CONTENT)
def request_completion(claim_id: int, body: CompletionRequestIn, db: Db, user: CurrentUser) -> None:
    claim = _locked_claim(db, claim_id)
    if claim.member_id != user.id:
        raise ClaimError(403, "forbidden", "Only the claim's owner can request completion.")
    _require_active(claim)
    if claim.completion_requested_at is not None:
        raise ClaimError(409, "completion_pending", "A completion request is already pending.")
    reason = body.reason.strip()
    if not reason:
        raise ClaimError(422, "reason_required", "Give a reason for requesting completion.")
    claim.completion_requested_at = datetime.now(UTC)
    claim.completion_request_reason = reason
    claim.completion_request_url = str(body.release_url) if body.release_url else None
    db.commit()


@router.post("/claims/{claim_id}/renew", response_model=ClaimOut)
def renew(claim_id: int, db: Db, user: CurrentUser) -> ClaimOut:
    renewed = renew_claim(db, claim_id, user)
    db.commit()
    return claim_out(db, renewed, user)


@router.post("/claims/{claim_id}/extend", response_model=ClaimOut)
def extend(claim_id: int, body: ExtendIn, db: Db, manager: Manager) -> ClaimOut:
    extended = extend_claim(db, claim_id, manager, body.days, body.reason)
    activity.record(
        db,
        manager,
        "claim.extended",
        activity.claim_target(extended),
        days=body.days,
        reason=body.reason,
        **activity.claim_details(db, extended),
    )
    db.commit()
    return claim_out(db, extended, manager)


@router.get("/claims/active", response_model=list[ClaimOut])
def all_active(db: Db, _manager: Manager) -> list[ClaimOut]:
    """Every active claim, soonest expiry first (managers)."""
    rows = db.scalars(
        select(Claim)
        .where(Claim.state == "active")
        .order_by(Claim.expires_at.asc().nulls_last(), Claim.created_at, Claim.id)
    ).all()
    return claims_out(db, list(rows), _manager)


@router.get("/me/claims", response_model=list[ClaimOut])
def my_claims(db: Db, user: CurrentUser) -> list[ClaimOut]:
    """The member's active claims, soonest expiry first, then newest."""
    rows = db.scalars(
        select(Claim)
        .where(Claim.member_id == user.id, Claim.state == "active")
        .order_by(Claim.expires_at.asc().nulls_last(), Claim.created_at.desc(), Claim.id.desc())
    ).all()
    return claims_out(db, list(rows), user)


# ---------------------------------------------------------------- history


class EventOut(BaseModel):
    kind: str
    actor: str | None
    reason: str | None
    expires_at: datetime | None
    at: datetime


class ClaimDetailOut(ClaimOut):
    events: list[EventOut]


class HistoryPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ClaimOut]


State = Literal["active", "completed", "canceled", "expired"]
HistorySort = Literal["newest", "oldest", "title", "closed"]


@router.get("/claims/history", response_model=HistoryPageOut)
def history(
    db: Db,
    user: CurrentUser,
    everyone: bool = False,
    member: str | None = Query(default=None, max_length=64),
    state: State | None = None,
    media_type: MediaType | None = None,
    q: str | None = Query(default=None, max_length=100),
    sort: HistorySort = "newest",
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> HistoryPageOut:
    """Claims in every state, newest first unless `sort` says otherwise. `q` matches the
    title. Members see their own unless `everyone`."""
    conds = []
    if member:
        conds.append(func.lower(User.username) == member.lower())
    elif not everyone:
        conds.append(Claim.member_id == user.id)
    if state:
        conds.append(Claim.state == state)
    if media_type:
        conds.append(Claim.media_type == media_type)
    if q and q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conds.append(Claim.title_snapshot.ilike(f"%{escaped}%", escape="\\"))
    base = select(Claim).join(User, User.id == Claim.member_id).where(*conds)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    order = {
        "newest": (Claim.created_at.desc(), Claim.id.desc()),
        "oldest": (Claim.created_at.asc(), Claim.id.asc()),
        "title": (
            func.lower(Claim.title_snapshot),
            Claim.season_number.asc().nulls_first(),
            Claim.id,
        ),
        "closed": (Claim.closed_at.desc().nulls_first(), Claim.id.desc()),
    }[sort]
    rows = db.scalars(base.order_by(*order).limit(page_size).offset((page - 1) * page_size)).all()
    return HistoryPageOut(
        total=total, page=page, page_size=page_size, items=claims_out(db, list(rows), user)
    )


def _events(db: Db, claim_ids: list[int]) -> dict[int, list[EventOut]]:
    out: dict[int, list[EventOut]] = {cid: [] for cid in claim_ids}
    rows = db.execute(
        select(ClaimEvent, User.username)
        .outerjoin(User, User.id == ClaimEvent.actor_id)
        .where(ClaimEvent.claim_id.in_(claim_ids))
        .order_by(ClaimEvent.at, ClaimEvent.id)
    ).all()
    for event, actor in rows:
        out[event.claim_id].append(
            EventOut(
                kind=event.kind,
                actor=actor,
                reason=event.reason,
                expires_at=event.expires_at,
                at=event.at,
            )
        )
    return out


def _details(db: Db, claims: list[Claim], viewer: User) -> list[ClaimDetailOut]:
    events = _events(db, [c.id for c in claims])
    return [
        ClaimDetailOut(**base.model_dump(), events=events[base.id])
        for base in claims_out(db, claims, viewer)
    ]


@router.get("/claims/{claim_id}", response_model=ClaimDetailOut)
def claim_detail(claim_id: int, db: Db, user: CurrentUser) -> ClaimDetailOut:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such claim.")
    return _details(db, [claim], user)[0]


class SeasonOut(BaseModel):
    season_number: int
    name: str | None
    episode_count: int | None
    air_date: date | None
    # False for a season TMDB doesn't list that has a claim or a release.
    listed: bool


class GroupPartOut(BaseModel):
    name: str | None
    # Fractional when TMDB slots a part between two others; only whole orders are claimable.
    part_order: float | None
    episode_count: int | None
    # In TMDB's default numbering.
    first_season_number: int | None
    first_episode_number: int | None
    last_season_number: int | None
    last_episode_number: int | None
    air_date: date | None


class EpisodeGroupOut(BaseModel):
    """Another way TMDB splits the series (decision 0002). Display only."""

    id: str
    name: str | None
    # TMDB's group type: 1 original air date, 2 absolute, 3 DVD, 4 digital,
    # 5 story arc, 6 production, 7 TV.
    type: int | None
    parts: list[GroupPartOut]


class TitleBlockOut(BaseModel):
    id: int
    # None: the whole title is blocked.
    season_number: int | None
    reason: str
    blocked_at: datetime


class TitleHistoryOut(BaseModel):
    media_type: MediaType
    tmdb_id: int
    title: str | None
    # Catalog details for the title page header; None once the title left the catalog.
    original_title: str | None = None
    release_date: date | None = None
    poster_path: str | None = None
    imdb_id: str | None = None
    overview: str | None = None
    tagline: str | None = None
    # TMDB's 0-10 average and the votes behind it.
    vote_average: float | None = None
    vote_count: int | None = None
    # TMDB's release status ("Returning Series", ...).
    status: str | None = None
    # Minutes, movies only; episodes, series only.
    runtime: int | None = None
    episode_count: int | None = None
    popularity: float | None = None
    # ISO 639-1 ("en").
    original_language: str | None = None
    # ISO 3166-1 codes ("US", "GB").
    origin_countries: list[str] = []
    # Series only: TMDB's type ("Scripted", "Miniseries", ...) and last air date.
    series_type: str | None = None
    last_air_date: date | None = None
    genres: list[str] = []
    # False once the title left the catalog.
    in_catalog: bool = True
    # Series only: TMDB's seasons plus unlisted ones with a claim or a release.
    seasons: list[SeasonOut]
    # Series only: TMDB's episode groups, for members to pick a season number from.
    episode_groups: list[EpisodeGroupOut] = []
    claims: list[ClaimDetailOut]
    releases: list[dict]
    # Managers' blocks on new claims (docs/scope/blocked-titles.md).
    blocks: list[TitleBlockOut] = []
    # Tracker requests for this title (open first), by season and variant.
    requests: list[RequestOut] = []


@router.get("/titles/{media_type}/{tmdb_id}/history", response_model=TitleHistoryOut)
def title_history(
    media_type: MediaType, tmdb_id: int, db: Db, user: CurrentUser
) -> TitleHistoryOut:
    """Every claim and release for a title, across seasons and variants."""
    entry = db.scalar(
        select(CatalogTitle).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    )
    title = entry.title if entry else None
    claims = list(
        db.scalars(
            select(Claim)
            .where(Claim.media_type == media_type, Claim.tmdb_id == tmdb_id)
            .order_by(Claim.season_number.nulls_first(), Claim.created_at.desc(), Claim.id.desc())
        )
    )
    if title is None:
        # Left the catalog: fall back to the name recorded with a claim.
        title = claims[0].title_snapshot if claims else None
    if title is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown title.")
    seasons = (
        [SeasonOut(**vars(r)) for r in series_seasons(db, tmdb_id)] if media_type == "tv" else []
    )
    groups: dict[str, EpisodeGroupOut] = {}
    if media_type == "tv":
        for p in db.scalars(
            select(CatalogEpisodeGroupPart)
            .where(CatalogEpisodeGroupPart.series_id == tmdb_id)
            .order_by(
                CatalogEpisodeGroupPart.group_type.nulls_last(),
                CatalogEpisodeGroupPart.group_name,
                CatalogEpisodeGroupPart.group_id,
                CatalogEpisodeGroupPart.part_order.nulls_last(),
            )
        ):
            group = groups.setdefault(
                p.group_id,
                EpisodeGroupOut(id=p.group_id, name=p.group_name, type=p.group_type, parts=[]),
            )
            group.parts.append(GroupPartOut.model_validate(p, from_attributes=True))
    genres = list(
        db.scalars(
            select(CatalogGenre.name)
            .join(
                CatalogTitleGenre,
                (CatalogTitleGenre.media_type == CatalogGenre.media_type)
                & (CatalogTitleGenre.genre_id == CatalogGenre.id),
            )
            .where(CatalogTitleGenre.media_type == media_type, CatalogTitleGenre.tmdb_id == tmdb_id)
            .where(CatalogGenre.name.is_not(None))
            .order_by(CatalogGenre.name)
        )
    )
    profile = current_profile(db)
    release_rows = db.scalars(
        select(Release)
        .where(Release.media_type == media_type, Release.tmdb_id == tmdb_id, release_counts())
        .order_by(Release.season_number.nulls_first(), Release.first_seen_at)
    ).all()
    seen = seen_on_map(db, [r.id for r in release_rows])
    releases = [
        {
            "id": r.id,
            "season_number": r.season_number,
            "variant_key": r.variant_key,
            "variant_label": profile.label_or_key(r.variant_key),
            "title": r.title_snapshot,
            "name": r.name,
            "first_seen_at": r.first_seen_at,
            "seen_on": [
                {
                    "source": x.source,
                    "source_label": x.source_label,
                    "url": x.url,
                    "withdrawn": x.withdrawn,
                }
                for x in seen.get(r.id, [])
            ],
        }
        for r in release_rows
    ]
    return TitleHistoryOut(
        media_type=media_type,
        tmdb_id=tmdb_id,
        title=title,
        original_title=entry.original_title if entry else None,
        release_date=entry.release_date if entry else None,
        poster_path=entry.poster_path if entry else None,
        imdb_id=entry.imdb_id if entry else None,
        overview=entry.overview if entry else None,
        tagline=entry.tagline if entry else None,
        vote_average=entry.vote_average if entry else None,
        vote_count=entry.vote_count if entry else None,
        status=entry.status if entry else None,
        runtime=entry.runtime if entry else None,
        episode_count=entry.episode_count if entry else None,
        popularity=entry.popularity if entry else None,
        original_language=entry.original_language if entry else None,
        origin_countries=[c for c in (entry.origin_country or "").split(",") if c] if entry else [],
        series_type=entry.series_type if entry else None,
        last_air_date=entry.last_air_date if entry else None,
        genres=genres,
        in_catalog=entry is not None,
        seasons=seasons,
        episode_groups=list(groups.values()),
        claims=_details(db, claims, user),
        releases=releases,
        blocks=[
            TitleBlockOut.model_validate(b, from_attributes=True)
            for b in for_title(db, media_type, tmdb_id)
        ],
        requests=[
            RequestOut.model_validate(r, from_attributes=True)
            for r in list_requests(
                db, RequestFilter(title=(media_type, tmdb_id)), page_size=50, profile=profile
            )[1]
        ],
    )
