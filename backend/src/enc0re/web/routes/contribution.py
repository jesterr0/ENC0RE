"""Contribution module routes (docs/reference/decisions/0004-contribution.md).

Every route but the settings answers 404 `module_disabled` while the module is
off, for every role. Settings stay reachable so a manager can switch it on.
"""

from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from enc0re import activity
from enc0re.contribution import (
    STATUS_ORDER,
    ContributionError,
    MemberView,
    Rule,
    Rules,
    Summary,
    adjust,
    backfill,
    dismiss_notice,
    enabled,
    member_view,
    notice,
    recompute_member,
    refresh_standings,
    set_value,
    summaries,
)
from enc0re.models import Claim, ContributionEntry, User
from enc0re.settings import get_setting, set_setting
from enc0re.variants import current_profile
from enc0re.web.deps import Admin, CurrentUser, Db, Manager

router = APIRouter(prefix="/contribution", tags=["contribution"])

Status = Literal["on_track", "at_risk", "below", "new"]


def require_enabled(db: Db) -> None:
    if not enabled(db):
        raise ContributionError(404, "module_disabled", "Contribution tracking is off.")


Enabled = [Depends(require_enabled)]


# ---------------------------------------------------------------- settings


class SettingsOut(BaseModel):
    enabled: bool
    window_days: int
    rules: list[Rule]
    round_up_seasons: bool
    minimum: float | None
    grace_days: int
    warning_days: int
    # Completed claims without an entry: what a backfill would add.
    unbackfilled: int
    backfilled: int | None = None


class SettingsPatch(BaseModel):
    enabled: bool | None = None
    window_days: int | None = Field(default=None, ge=1, le=3650)
    rules: list[Rule] | None = Field(default=None, min_length=1, max_length=32)
    round_up_seasons: bool | None = None
    # Send null for "no minimum". Omit the field to leave it unchanged.
    minimum: float | None = Field(default=None, ge=0, le=100_000)
    grace_days: int | None = Field(default=None, ge=0, le=3650)
    warning_days: int | None = Field(default=None, ge=0, le=3650)
    # Create entries for past completions under the (new) rules.
    backfill: bool = False


def _settings_out(db: Db, backfilled: int | None = None) -> SettingsOut:
    unbackfilled = db.scalar(
        select(func.count())
        .select_from(Claim)
        .outerjoin(ContributionEntry, ContributionEntry.claim_id == Claim.id)
        .where(Claim.state == "completed", ContributionEntry.id.is_(None))
    )
    return SettingsOut(
        enabled=get_setting(db, "contribution.enabled"),
        window_days=get_setting(db, "contribution.window_days"),
        rules=Rules(rules=get_setting(db, "contribution.rules")).rules,
        round_up_seasons=get_setting(db, "contribution.round_up_seasons"),
        minimum=get_setting(db, "contribution.minimum"),
        grace_days=get_setting(db, "contribution.grace_days"),
        warning_days=get_setting(db, "contribution.warning_days"),
        unbackfilled=unbackfilled,
        backfilled=backfilled,
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Db, _manager: Admin) -> SettingsOut:
    return _settings_out(db)


@router.patch("/settings", response_model=SettingsOut)
def update_settings(body: SettingsPatch, db: Db, manager: Admin) -> SettingsOut:
    keys = [f"contribution.{n}" for n in CONTRIBUTION_SETTINGS]
    with activity.watch_settings(
        db, manager, "settings.contribution", keys, long=("contribution.rules",)
    ):
        _apply_settings(body, db, manager)
    backfilled = backfill(db) if body.backfill else None
    refresh_standings(db)
    db.commit()
    return _settings_out(db, backfilled)


CONTRIBUTION_SETTINGS = (
    "enabled",
    "rules",
    "window_days",
    "round_up_seasons",
    "grace_days",
    "warning_days",
    "minimum",
)


def _apply_settings(body: SettingsPatch, db: Db, manager: Admin) -> None:
    if body.rules is not None:
        try:
            Rules(rules=body.rules)
        except ValidationError as exc:
            raise ContributionError(422, "bad_rules", exc.errors()[0]["msg"]) from None
        rules = [r.model_dump() for r in body.rules]
        set_setting(db, "contribution.rules", rules, actor_id=manager.id)
    for name in ("enabled", "window_days", "round_up_seasons", "grace_days", "warning_days"):
        value = getattr(body, name)
        if value is not None:
            set_setting(db, f"contribution.{name}", value, actor_id=manager.id)
    if "minimum" in body.model_fields_set:
        set_setting(db, "contribution.minimum", body.minimum, actor_id=manager.id)


# ---------------------------------------------------------------- views


class SummaryOut(BaseModel):
    member_id: int
    username: str
    joined_at: datetime
    active_points: float
    all_time_points: float
    falling_points: float
    last_completion: datetime | None
    needs_value: int
    status: Status
    # The member's own minimum (a member label's override, else the site-wide
    # one), or null; null too when exempt.
    minimum: float | None
    exempt: bool


class EntryClaimOut(BaseModel):
    id: int
    title: str
    media_type: str
    tmdb_id: int
    season_number: int | None
    variant_label: str


class EntryOut(BaseModel):
    id: int
    kind: Literal["claim", "adjustment"]
    # None: needs a value from a manager (counts as 0).
    points: float | None
    episodes: int | None
    rule: str | None
    earned_at: datetime
    falls_off_at: datetime
    active: bool
    reason: str | None
    category: str | None
    actor: str | None
    claim: EntryClaimOut | None


class PendingOut(BaseModel):
    claim: EntryClaimOut
    points: float | None
    episodes: int | None
    rule: str


class NoticeOut(BaseModel):
    status: Literal["at_risk", "below"]
    since: datetime


class MemberOut(BaseModel):
    summary: SummaryOut
    minimum: float | None
    window_days: int
    warning_days: int
    entries: list[EntryOut]
    pending: list[PendingOut]
    notice: NoticeOut | None = None


def _summary_out(s: Summary) -> SummaryOut:
    return SummaryOut(
        member_id=s.member_id,
        username=s.username,
        joined_at=s.joined_at,
        active_points=s.active,
        all_time_points=s.all_time,
        falling_points=s.falling,
        last_completion=s.last_completion,
        needs_value=s.needs_value,
        status=s.status,
        minimum=s.minimum,
        exempt=s.exempt,
    )


def _claim_out(claim: Claim, label) -> EntryClaimOut:
    return EntryClaimOut(
        id=claim.id,
        title=claim.title_snapshot,
        media_type=claim.media_type,
        tmdb_id=claim.tmdb_id,
        season_number=claim.season_number,
        variant_label=label(claim.variant_key),
    )


def _member_out(db: Db, view: MemberView, *, with_notice: bool = False) -> MemberOut:
    label = current_profile(db).label_or_key
    actor_ids = {e.entry.actor_id for e in view.entries if e.entry.actor_id}
    actors = dict(db.execute(select(User.id, User.username).where(User.id.in_(actor_ids))).all())
    standing = notice(db, view.summary.member_id) if with_notice else None
    return MemberOut(
        summary=_summary_out(view.summary),
        minimum=view.summary.minimum,
        window_days=get_setting(db, "contribution.window_days"),
        warning_days=get_setting(db, "contribution.warning_days"),
        entries=[
            EntryOut(
                id=e.entry.id,
                kind=e.entry.kind,
                points=float(e.entry.points) if e.entry.points is not None else None,
                episodes=e.entry.episodes,
                rule=e.entry.rule,
                earned_at=e.entry.earned_at,
                falls_off_at=e.falls_off_at,
                active=e.active,
                reason=e.entry.reason,
                category=e.entry.category,
                actor=actors.get(e.entry.actor_id),
                claim=_claim_out(e.claim, label) if e.claim else None,
            )
            for e in view.entries
        ],
        pending=[
            PendingOut(
                claim=_claim_out(p.claim, label),
                points=float(p.value.points) if p.value.points is not None else None,
                episodes=p.value.episodes,
                rule=p.value.rule,
            )
            for p in view.pending
        ],
        notice=NoticeOut(status=standing.status, since=standing.since) if standing else None,
    )


def _view(db: Db, member_id: int, include_old: bool = False) -> MemberView:
    view = member_view(db, member_id, include_old=include_old)
    if view is None:
        raise ContributionError(404, "not_found", "No such active member.")
    return view


@router.get("/me", response_model=MemberOut, dependencies=Enabled)
def my_contribution(db: Db, user: CurrentUser, all: bool = False) -> MemberOut:
    return _member_out(db, _view(db, user.id, all), with_notice=True)


@router.post("/notice/dismiss", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled)
def dismiss(db: Db, user: CurrentUser) -> Response:
    dismiss_notice(db, user.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/members", response_model=list[SummaryOut], dependencies=Enabled)
def members(db: Db, _manager: Manager, status: Status | None = None) -> list[SummaryOut]:
    """Every active member, below first, then at risk, new, on track."""
    rows = [s for s in summaries(db) if status is None or s.status == status]
    rows.sort(key=lambda s: (STATUS_ORDER[s.status], s.active, s.username.lower()))
    return [_summary_out(s) for s in rows]


@router.get("/members/{member_id}", response_model=MemberOut, dependencies=Enabled)
def member(member_id: int, db: Db, _manager: Manager, all: bool = False) -> MemberOut:
    return _member_out(db, _view(db, member_id, all))


Reason = Annotated[str, Field(min_length=1, max_length=500)]


class AdjustIn(BaseModel):
    points: float = Field(ge=-100_000, le=100_000)
    reason: Reason
    category: Literal["bonus", "correction", "carry_over", "other"] | None = None
    # Backdate it: earned on this day (UTC midnight) instead of now. Older than
    # the window, it counts toward all-time points only.
    earned_on: date | None = None


class PointsIn(BaseModel):
    points: float = Field(ge=0, le=100_000)
    reason: Reason


@router.post("/members/{member_id}/adjustments", response_model=MemberOut, dependencies=Enabled)
def add_adjustment(member_id: int, body: AdjustIn, db: Db, manager: Manager) -> MemberOut:
    if body.points == 0:
        raise ContributionError(422, "zero_points", "An adjustment needs points.")
    _view(db, member_id)  # an active member
    earned_at = datetime.combine(body.earned_on, time(), tzinfo=UTC) if body.earned_on else None
    adjust(db, member_id, body.points, body.reason.strip(), manager, earned_at, body.category)
    member = db.get(User, member_id)
    activity.record(
        db,
        manager,
        "contribution.adjusted",
        activity.member_target(member),
        points=body.points,
        reason=body.reason.strip(),
        category=body.category,
        earned_on=body.earned_on,
    )
    db.commit()
    return _member_out(db, _view(db, member_id))


@router.put("/entries/{entry_id}/points", response_model=MemberOut, dependencies=Enabled)
def set_points(entry_id: int, body: PointsIn, db: Db, manager: Manager) -> MemberOut:
    old = db.get(ContributionEntry, entry_id)
    before = old.points if old is not None else None
    entry = set_value(db, entry_id, body.points, body.reason.strip(), manager)
    claim = db.get(Claim, entry.claim_id) if entry.claim_id else None
    activity.record(
        db,
        manager,
        "contribution.value_set",
        activity.member_target(db.get(User, entry.member_id)),
        claim=activity.claim_target(claim)[2] if claim else None,
        changes={"points": [before, entry.points]},
        reason=body.reason.strip(),
    )
    db.commit()
    return _member_out(db, _view(db, entry.member_id))


class RecomputeOut(BaseModel):
    changed: int


@router.post("/members/{member_id}/recompute", response_model=RecomputeOut, dependencies=Enabled)
def recompute(member_id: int, db: Db, manager: Manager) -> RecomputeOut:
    _view(db, member_id)
    changed = recompute_member(db, member_id)
    activity.record(
        db,
        manager,
        "contribution.recomputed",
        activity.member_target(db.get(User, member_id)),
        changed=changed,
    )
    db.commit()
    return RecomputeOut(changed=changed)
