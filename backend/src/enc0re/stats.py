"""Group stats (docs/scope/stats.md): releases and completions per month and
per member, computed on each request from `claim`, `release` and, when the
contribution module is on, `contribution_entry`.

Months are calendar months in UTC. A completion is a claim in state
`completed`, at `closed_at`. A release is a `release` row, at
`coalesce(published_at, first_seen_at)`. A completed season's episodes come
from its contribution entry (the count taken at completion), else the
catalog's current count, else zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Integer, and_, case, extract, func, literal_column, select
from sqlalchemy.orm import Session

from enc0re import contribution
from enc0re.models import CatalogSeason, Claim, ContributionEntry, Release, User
from enc0re.releases import counts as release_counts

# A month as (year, month).
Month = tuple[int, int]

MAX_MONTHS = 600


class StatsError(ValueError):
    pass


def parse_month(value: str) -> Month:
    try:
        year, month = value.split("-")
        if len(year) != 4 or len(month) != 2:
            raise ValueError
        out = int(year), int(month)
    except ValueError:
        raise StatsError(f"Not a month (YYYY-MM): {value!r}.") from None
    if not (1 <= out[1] <= 12 and out[0] >= 1):
        raise StatsError(f"Not a month (YYYY-MM): {value!r}.")
    return out


def add_months(m: Month, n: int) -> Month:
    index = m[0] * 12 + (m[1] - 1) + n
    return index // 12, index % 12 + 1


def month_start(m: Month) -> datetime:
    return datetime(m[0], m[1], 1, tzinfo=UTC)


def months_between(start: Month, end: Month) -> list[Month]:
    out, m = [], start
    while m <= end:
        out.append(m)
        m = add_months(m, 1)
    return out


def default_range(today: date | None = None) -> tuple[Month, Month]:
    """The last 12 months, this one included."""
    today = today or datetime.now(UTC).date()
    end = (today.year, today.month)
    return add_months(end, -11), end


@dataclass
class MonthStats:
    month: Month
    releases: int = 0
    movies: int = 0
    seasons: int = 0
    episodes: int = 0


@dataclass
class MemberStats:
    id: int
    username: str
    active: bool
    movies: int = 0
    seasons: int = 0
    episodes: int = 0
    last_completed_at: datetime | None = None
    points: Decimal | None = None
    points_all_time: Decimal | None = None

    @property
    def completions(self) -> int:
        return self.movies + self.seasons


@dataclass
class Totals:
    releases: int = 0
    movies: int = 0
    seasons: int = 0
    episodes: int = 0
    members_completed: int = 0
    # Right now, not ranged.
    active_claims: int = 0
    active_members: int = 0


@dataclass
class Stats:
    start: Month
    end: Month
    totals: Totals
    months: list[MonthStats]
    members: list[MemberStats]
    years: list[int] = field(default_factory=list)


def _month_of(column):
    """Year and month of a timestamptz column, in UTC."""
    utc = func.timezone("UTC", column)
    return extract("year", utc).cast(Integer), extract("month", utc).cast(Integer)


def _episodes():
    return case(
        (
            Claim.media_type == "tv",
            func.coalesce(ContributionEntry.episodes, CatalogSeason.episode_count, 0),
        ),
        else_=0,
    )


def compute(db: Session, start: Month, end: Month, *, with_points: bool) -> Stats:
    if start > end:
        raise StatsError("The range starts after it ends.")
    if len(months_between(start, end)) > MAX_MONTHS:
        raise StatsError(f"The range is longer than {MAX_MONTHS} months.")
    lo, hi = month_start(start), month_start(add_months(end, 1))
    months = {m: MonthStats(m) for m in months_between(start, end)}

    # Completions, grouped by month, member and media type.
    year, month = _month_of(Claim.closed_at)
    episodes = _episodes()
    rows = db.execute(
        select(
            year,
            month,
            Claim.member_id,
            Claim.media_type,
            func.count(),
            func.sum(episodes),
        )
        .outerjoin(
            ContributionEntry,
            and_(ContributionEntry.claim_id == Claim.id, ContributionEntry.kind == "claim"),
        )
        .outerjoin(
            CatalogSeason,
            and_(
                CatalogSeason.series_id == Claim.tmdb_id,
                CatalogSeason.season_number == Claim.season_number,
            ),
        )
        .where(Claim.state == "completed", Claim.closed_at >= lo, Claim.closed_at < hi)
        .group_by(literal_column("1"), literal_column("2"), Claim.member_id, Claim.media_type)
    ).all()

    members: dict[int, MemberStats] = {}
    for user in db.scalars(select(User).where(User.is_active.is_(True))):
        members[user.id] = MemberStats(user.id, user.username, True)
    missing = {r.member_id for r in rows} - members.keys()
    if missing:
        for user in db.scalars(select(User).where(User.id.in_(missing))):
            members[user.id] = MemberStats(user.id, user.username, user.is_active)

    for y, m, member_id, media_type, count, eps in rows:
        bucket, person = months[(y, m)], members[member_id]
        eps = int(eps or 0)
        if media_type == "movie":
            bucket.movies += count
            person.movies += count
        else:
            bucket.seasons += count
            person.seasons += count
        bucket.episodes += eps
        person.episodes += eps

    last = dict(
        db.execute(
            select(Claim.member_id, func.max(Claim.closed_at))
            .where(Claim.state == "completed", Claim.member_id.in_(members.keys()))
            .group_by(Claim.member_id)
        ).all()
    )
    for member_id, at in last.items():
        members[member_id].last_completed_at = at

    # Releases, by publication (or first sighting) month.
    at = func.coalesce(Release.published_at, Release.first_seen_at)
    year, month = _month_of(at)
    for y, m, count in db.execute(
        select(year, month, func.count())
        .where(at >= lo, at < hi, release_counts())
        .group_by(literal_column("1"), literal_column("2"))
    ):
        months[(y, m)].releases += count

    if with_points:
        in_range = dict(
            db.execute(
                select(ContributionEntry.member_id, func.sum(ContributionEntry.points))
                .where(ContributionEntry.earned_at >= lo, ContributionEntry.earned_at < hi)
                .group_by(ContributionEntry.member_id)
            ).all()
        )
        all_time = dict(
            db.execute(
                select(ContributionEntry.member_id, func.sum(ContributionEntry.points)).group_by(
                    ContributionEntry.member_id
                )
            ).all()
        )
        for person in members.values():
            person.points = in_range.get(person.id) or Decimal(0)
            person.points_all_time = all_time.get(person.id) or Decimal(0)

    month_list = list(months.values())
    people = sorted(
        members.values(),
        key=lambda p: (-p.completions, -p.episodes, p.username.lower()),
    )
    totals = Totals(
        releases=sum(m.releases for m in month_list),
        movies=sum(m.movies for m in month_list),
        seasons=sum(m.seasons for m in month_list),
        episodes=sum(m.episodes for m in month_list),
        members_completed=sum(1 for p in people if p.completions),
        active_claims=db.scalar(select(func.count()).where(Claim.state == "active")) or 0,
        active_members=sum(1 for p in people if p.active),
    )
    return Stats(start, end, totals, month_list, people, years(db))


def years(db: Session) -> list[int]:
    """Years with a completion or a release, newest first."""
    completed = select(extract("year", func.timezone("UTC", Claim.closed_at)).cast(Integer)).where(
        Claim.state == "completed"
    )
    released = select(
        extract(
            "year", func.timezone("UTC", func.coalesce(Release.published_at, Release.first_seen_at))
        ).cast(Integer)
    ).where(release_counts())
    rows = db.scalars(completed.union(released)).all()
    return sorted({int(y) for y in rows if y is not None}, reverse=True)


def points_visible(db: Session, user: User) -> bool:
    return user.is_manager and contribution.enabled(db)
