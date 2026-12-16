"""Read API v1 (docs/reference/contracts/read-api.md): members' own tools, with a personal API token.

Only `Authorization: Bearer pt_…` is accepted here, never the session cookie,
and these tokens are accepted nowhere else. The routes in this file are
read-only; those that change things are in read_api_write.py and need a
write-scope token. There is no cookie, so there is no CSRF check. Response models are the contract: they are declared here,
separately from the browser API's, so the browser API can change freely.
"""

import math
from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select

from enc0re.auth.tokens import find_token
from enc0re.auth.totp import setup_required
from enc0re.contribution import enabled as contribution_enabled
from enc0re.contribution import summaries
from enc0re.labels import member_labels
from enc0re.models import ApiToken, Claim, User
from enc0re.models.users import InviteRole, Role
from enc0re.releases import ReleaseFilter, list_releases
from enc0re.settings import get_setting
from enc0re.tools import acknowledgments as tools_acknowledgments
from enc0re.tools import enabled as tools_enabled
from enc0re.tools import list_tools
from enc0re.tracker_requests import RequestFilter, list_requests
from enc0re.variants import current_profile
from enc0re.web.deps import Db
from enc0re.web.routes.claims import claims_out, title_history

VERSION = "1.2"
MAX_PAGE_SIZE = 100

MediaType = Literal["movie", "tv"]
State = Literal["active", "completed", "canceled", "expired"]


def _error(code: int, error: str, message: str, headers: dict | None = None) -> HTTPException:
    return HTTPException(code, {"code": error, "message": message}, headers=headers)


def token_row(request: Request, db: Db) -> ApiToken:
    """The personal API token the request carries."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value:
        raise _error(
            status.HTTP_401_UNAUTHORIZED,
            "token_required",
            "Send a personal API token: Authorization: Bearer pt_…",
            {"WWW-Authenticate": "Bearer"},
        )
    # Wrong tokens count toward the same per-address limit as failed logins
    # (web/security.py). A valid token doesn't clear the count: that would let
    # one member's token reset the limit for password guessing.
    limiter = request.app.state.login_limiter
    address = request.client.host if request.client else "unknown"
    if (wait := limiter.retry_after(address)) is not None:
        minutes = math.ceil(wait / 60)
        raise _error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate_limited",
            f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            {"Retry-After": str(wait)},
        )
    row = find_token(db, value)
    if row is None:
        limiter.fail(address)
        raise _error(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_token",
            "This API token is invalid or revoked, or its member is deactivated.",
            {"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    if setup_required(db, row.user):
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "two_factor_setup_required",
            "The group requires two-factor login: set it up on your Account page.",
        )
    return row


TokenRow = Annotated[ApiToken, Depends(token_row)]


def token_user(row: TokenRow) -> User:
    """The member whose personal API token the request carries."""
    return row.user


def write_user(row: TokenRow) -> User:
    """Like token_user, for routes that change something: needs a write-scope token."""
    if row.scope != "write":
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "write_scope_required",
            "This token is read-only: create a token with write access on your Account page.",
        )
    return row.user


TokenUser = Annotated[User, Depends(token_user)]
WriteUser = Annotated[User, Depends(write_user)]

router = APIRouter(prefix="/api/v1", tags=["read api v1"])


# ---------------------------------------------------------------- /me


class GroupOut(BaseModel):
    name: str


class ContributionOut(BaseModel):
    active_points: float
    all_time_points: float
    status: Literal["on_track", "at_risk", "below", "new"]


class LabelOut(BaseModel):
    name: str
    color: str
    icon: str | None


class MeOut(BaseModel):
    id: int
    username: str
    role: InviteRole
    account_role: Role
    member_since: datetime
    group: GroupOut
    # Null while the group doesn't track contribution.
    contribution: ContributionOut | None = None
    # The member's labels that members can see, in display order.
    labels: list[LabelOut] = []


@router.get("/me", response_model=MeOut)
def me(db: Db, user: TokenUser) -> MeOut:
    """The token's member. 200 means an active member; 401 means not (any more)."""
    return MeOut(
        id=user.id,
        username=user.username,
        role="manager" if user.is_staff else "member",
        account_role=user.role,
        member_since=user.created_at,
        group=GroupOut(name=get_setting(db, "group.name")),
        contribution=_contribution(db, user.id),
        # Visible labels only, even for managers: a token is for the member's own tools.
        labels=[
            LabelOut(name=x.name, color=x.color, icon=x.icon)
            for x in member_labels(db, user.id, include_hidden=False)
        ],
    )


def _contribution(db: Db, member_id: int) -> ContributionOut | None:
    if not contribution_enabled(db):
        return None
    found = summaries(db, member_id=member_id)
    if not found:
        return None
    s = found[0]
    return ContributionOut(active_points=s.active, all_time_points=s.all_time, status=s.status)


# ---------------------------------------------------------------- /claims


class CompletionOut(BaseModel):
    mode: str
    release_name: str | None
    source: str | None
    published_at: datetime | None
    url: str | None


class VariantPartOut(BaseModel):
    """One attribute or qualifier of a claim's variant (read API 1.2)."""

    key: str
    label: str
    value: str
    value_label: str


class ClaimOut(BaseModel):
    id: int
    media_type: MediaType
    tmdb_id: int
    season_number: int | None
    variant_key: str
    variant_label: str
    title: str
    state: State
    created_at: datetime
    renewed_at: datetime | None
    expires_at: datetime | None
    closed_at: datetime | None
    close_reason: str | None
    completion: CompletionOut | None
    # Only with `include=attributes` (read API 1.2); left out of the answer otherwise.
    attributes: list[VariantPartOut] | None = None
    qualifiers: list[VariantPartOut] | None = None


class ClaimPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ClaimOut]


@router.get("/claims", response_model=ClaimPageOut, response_model_exclude_unset=True)
def my_claims(
    db: Db,
    user: TokenUser,
    state: State | None = None,
    include: Annotated[list[Literal["attributes"]], Query()] = [],  # noqa: B006
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
) -> ClaimPageOut:
    """The token owner's claims in every state (or one), newest first."""
    conds = [Claim.member_id == user.id]
    if state:
        conds.append(Claim.state == state)
    total = db.scalar(select(func.count()).select_from(Claim).where(*conds))
    rows = db.scalars(
        select(Claim)
        .where(*conds)
        .order_by(Claim.created_at.desc(), Claim.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    items = [ClaimOut.model_validate(c.model_dump()) for c in claims_out(db, list(rows))]
    if "attributes" in include:
        profile = current_profile(db)
        for item in items:
            attributes, qualifiers = profile.describe(item.variant_key)
            item.attributes = [VariantPartOut(**asdict(p)) for p in attributes]
            item.qualifiers = [VariantPartOut(**asdict(p)) for p in qualifiers]
    return ClaimPageOut(total=total, page=page, page_size=page_size, items=items)


# ---------------------------------------------------------------- /titles


class SeasonOut(BaseModel):
    season_number: int
    name: str | None
    episode_count: int | None
    air_date: date | None
    listed: bool


class VariantOut(BaseModel):
    key: str
    label: str


class ActiveClaimOut(BaseModel):
    id: int
    member: str
    created_at: datetime
    expires_at: datetime | None


class WorkOut(BaseModel):
    """One claimable unit: a movie or a season, in one variant."""

    season_number: int | None
    variant_key: str
    # Like Browse: released wins over claimed.
    state: Literal["open", "claimed", "released"]
    released: bool
    claim: ActiveClaimOut | None


class TitleReleaseOut(BaseModel):
    id: int
    season_number: int | None
    variant_key: str
    name: str | None
    first_seen_at: datetime


class BlockOut(BaseModel):
    """A manager's block on new claims (read API 1.5). season_number None: the
    whole title. Who blocked it is left out."""

    season_number: int | None
    reason: str
    blocked_at: datetime


class TitleOut(BaseModel):
    media_type: MediaType
    tmdb_id: int
    title: str | None
    original_title: str | None
    release_date: date | None
    poster_path: str | None
    imdb_id: str | None
    in_catalog: bool
    seasons: list[SeasonOut]
    variants: list[VariantOut]
    works: list[WorkOut]
    releases: list[TitleReleaseOut]
    blocks: list[BlockOut]


@router.get("/titles/{media_type}/{tmdb_id}", response_model=TitleOut)
def title(media_type: MediaType, tmdb_id: int, db: Db, user: TokenUser) -> TitleOut:
    """What the title page shows: seasons, and each variant's state with its active claim."""
    try:
        page = title_history(media_type, tmdb_id, db, user)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise _error(exc.status_code, "not_found", "Unknown title.") from None
        raise
    profile = current_profile(db)
    variants = [VariantOut(key=v.key, label=v.label) for v in profile.variants]
    released = {(r["season_number"], r["variant_key"]) for r in page.releases}
    claims = {
        (c.season_number, c.variant_key): ActiveClaimOut(
            id=c.id, member=c.member, created_at=c.created_at, expires_at=c.expires_at
        )
        for c in page.claims
        if c.state == "active"
    }
    seasons: list[int | None] = (
        [s.season_number for s in page.seasons] if media_type == "tv" else [None]
    )
    # Qualified variants (decision 0003) are listed only where a
    # claim or a release has one, after the base variants.
    qualified = sorted(
        {k for _, k in [*released, *claims] if k not in profile.keys and profile.claimable(k)},
        key=profile.label_or_key,
    )
    variants += [VariantOut(key=k, label=profile.label_or_key(k)) for k in qualified]
    seen = released | set(claims)
    works = []
    for season in seasons:
        for v in variants:
            key = (season, v.key)
            if v.key in qualified and key not in seen:
                continue
            claim = claims.get(key)
            is_released = key in released
            works.append(
                WorkOut(
                    season_number=season,
                    variant_key=v.key,
                    state="released" if is_released else "claimed" if claim else "open",
                    released=is_released,
                    claim=claim,
                )
            )
    return TitleOut(
        media_type=page.media_type,
        tmdb_id=page.tmdb_id,
        title=page.title,
        original_title=page.original_title,
        release_date=page.release_date,
        poster_path=page.poster_path,
        imdb_id=page.imdb_id,
        in_catalog=page.in_catalog,
        seasons=[SeasonOut.model_validate(s.model_dump()) for s in page.seasons],
        variants=variants,
        works=works,
        releases=[TitleReleaseOut.model_validate(r) for r in page.releases],
        blocks=[
            BlockOut(season_number=b.season_number, reason=b.reason, blocked_at=b.blocked_at)
            for b in page.blocks
        ],
    )


# ---------------------------------------------------------------- /releases


class SeenOnOut(BaseModel):
    source: str
    source_label: str
    url: str | None
    published_at: datetime


class ReleaseOut(BaseModel):
    id: int
    media_type: MediaType
    tmdb_id: int
    season_number: int | None
    variant_key: str
    variant_label: str
    title: str
    poster_path: str | None
    name: str | None
    group_tag: str | None
    published_at: datetime | None
    first_seen_at: datetime
    seen_on: list[SeenOnOut]


class ReleasePageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ReleaseOut]


@router.get("/releases", response_model=ReleasePageOut)
def releases(
    db: Db,
    _user: TokenUser,
    q: str | None = Query(default=None, max_length=100),
    media_type: MediaType | None = None,
    variant_key: str | None = Query(default=None, max_length=255),
    seen_on: str | None = Query(default=None, max_length=32),
    not_seen_on: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
) -> ReleasePageOut:
    """The group's recorded releases, newest first, with the sources each was seen on."""
    total, rows = list_releases(
        db,
        ReleaseFilter(q, media_type, variant_key, seen_on, not_seen_on),
        page=page,
        page_size=page_size,
    )
    # A source's withdrawn sighting of a release that still counts elsewhere is
    # left out here; the browser's list shows it struck through.
    for r in rows:
        r.seen_on = [s for s in r.seen_on if not s.withdrawn]
    items = [ReleaseOut.model_validate(asdict(r)) for r in rows]
    return ReleasePageOut(total=total, page=page, page_size=page_size, items=items)


# ---------------------------------------------------------------- /tools


class ToolReleaseOut(BaseModel):
    version: str
    important: bool
    created_at: datetime


class ToolOut(BaseModel):
    id: int
    name: str
    download_url: str | None
    latest: ToolReleaseOut | None
    # Whether the token's member confirmed the newest release; null while
    # acknowledgments are off. True when the tool has no release yet.
    up_to_date: bool | None


@router.get("/tools", response_model=list[ToolOut])
def tools(db: Db, user: TokenUser) -> list[ToolOut]:
    """The group's tools in their order, each with its newest release."""
    if not tools_enabled(db):
        raise _error(status.HTTP_404_NOT_FOUND, "module_disabled", "The Tools module is off.")
    acks = tools_acknowledgments(db)
    return [
        ToolOut(
            id=v.tool.id,
            name=v.tool.name,
            download_url=v.tool.download_url,
            latest=ToolReleaseOut(
                version=v.latest.version,
                important=v.latest.important,
                created_at=v.latest.created_at,
            )
            if v.latest
            else None,
            up_to_date=v.up_to_date if acks else None,
        )
        for v in list_tools(db, user.id)
    ]


# ---------------------------------------------------------------- /requests


class RewardOut(BaseModel):
    amount: float
    unit: str


class RequestOut(BaseModel):
    id: int
    source: str
    source_label: str
    name: str
    url: str | None
    requested_at: datetime
    # The tracker's status, or `filled` once a release of the group was found.
    status: Literal["open", "pending", "filled"]
    # The group's release was found for it, whatever the tracker says.
    fulfilled: bool
    claimed_on_tracker: bool | None
    reward: RewardOut | None
    # False while the request has no title yet; the fields below are then null.
    matched: bool
    media_type: MediaType | None
    tmdb_id: int | None
    title: str | None
    season_number: int | None
    episode_number: int | None
    # null: any variant of the title or season.
    variant_key: str | None
    variant_label: str | None
    # A member with an active claim on the request's unit.
    claimed_by: str | None


class RequestPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[RequestOut]


@router.get("/requests", response_model=RequestPageOut)
def requests(
    db: Db,
    _user: TokenUser,
    status_: Literal["open", "pending", "filled", "all"] = Query(default="open", alias="status"),
    media_type: MediaType | None = None,
    source: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
) -> RequestPageOut:
    """Tracker requests, open first (highest reward, then oldest). `status` defaults
    to `open`; `all` lists every status."""
    total, rows = list_requests(
        db,
        RequestFilter(
            state=None if status_ == "all" else status_, source=source, media_type=media_type
        ),
        page=page,
        page_size=page_size,
    )
    items = [
        RequestOut(
            id=r.id,
            source=r.source,
            source_label=r.source_label,
            name=r.name,
            url=r.url,
            requested_at=r.requested_at,
            status=r.state,
            fulfilled=r.fulfilled,
            claimed_on_tracker=r.claimed_on_tracker,
            reward=(
                RewardOut(amount=float(r.reward_amount), unit=r.reward_unit)
                if r.reward_amount is not None and r.reward_unit
                else None
            ),
            matched=r.match_status == "matched",
            media_type=r.media_type,
            tmdb_id=r.tmdb_id,
            title=r.title,
            season_number=r.season_number,
            episode_number=r.episode_number,
            variant_key=r.variant_key,
            variant_label=r.variant_label,
            claimed_by=r.claimed_by,
        )
        for r in rows
    ]
    return RequestPageOut(total=total, page=page, page_size=page_size, items=items)
