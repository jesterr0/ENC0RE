"""Group stats page (docs/scope/stats.md). Every signed-in member; per-member
contribution points only for managers with the module on."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from enc0re import stats
from enc0re.web.deps import CurrentUser, Db

router = APIRouter(tags=["stats"])


class TotalsOut(BaseModel):
    releases: int
    movies: int
    seasons: int
    episodes: int
    members_completed: int
    active_claims: int
    active_members: int


class MonthOut(BaseModel):
    month: str
    releases: int
    movies: int
    seasons: int
    episodes: int


class MemberOut(BaseModel):
    id: int
    username: str
    active: bool
    movies: int
    seasons: int
    episodes: int
    last_completed_at: datetime | None
    # Present only for managers with the contribution module on.
    points: float | None = None
    points_all_time: float | None = None


class StatsOut(BaseModel):
    start: str
    end: str
    totals: TotalsOut
    months: list[MonthOut]
    members: list[MemberOut]
    years: list[int]
    points: bool


def _fmt(m: stats.Month) -> str:
    return f"{m[0]:04d}-{m[1]:02d}"


@router.get("/stats", response_model=StatsOut)
def get_stats(
    db: Db,
    user: CurrentUser,
    start: str | None = Query(default=None, alias="from", max_length=7),
    end: str | None = Query(default=None, alias="to", max_length=7),
) -> StatsOut:
    """Releases and completions per month and per member, `from`..`to` (YYYY-MM,
    UTC months, both included). Default: the last 12 months."""
    default_start, default_end = stats.default_range()
    try:
        lo = stats.parse_month(start) if start else None
        hi = stats.parse_month(end) if end else default_end
        if lo is None:
            lo = stats.add_months(hi, -11) if end else default_start
        with_points = stats.points_visible(db, user)
        result = stats.compute(db, lo, hi, with_points=with_points)
    except stats.StatsError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return StatsOut(
        start=_fmt(result.start),
        end=_fmt(result.end),
        totals=TotalsOut(**vars(result.totals)),
        months=[
            MonthOut(
                month=_fmt(m.month),
                releases=m.releases,
                movies=m.movies,
                seasons=m.seasons,
                episodes=m.episodes,
            )
            for m in result.months
        ],
        members=[
            MemberOut(
                id=p.id,
                username=p.username,
                active=p.active,
                movies=p.movies,
                seasons=p.seasons,
                episodes=p.episodes,
                last_completed_at=p.last_completed_at,
                points=None if p.points is None else float(p.points),
                points_all_time=None if p.points_all_time is None else float(p.points_all_time),
            )
            for p in result.members
        ],
        years=result.years,
        points=with_points,
    )
