"""The group's recorded releases, for members (docs/scope/observe-only-sources.md).

One query serves the browser's Releases page and the read API's
`GET /api/v1/releases`; each declares its own response model.

A release is "seen on" a source when one of that source's live sightings
points at it and a manager hasn't dismissed that sighting. Review-mode
sightings point at a release only once a manager confirms them, so they count
only then.

A release counts (Browse, Suggestions, the claim form, this list, stats) only
while it has a live sighting: one its source hasn't withdrawn
(docs/scope/withdrawn-sightings.md). Releases recorded before sightings
existed have none and keep counting. `counts()` and `counts_sql()` are the one
definition; every query that treats a release as existing uses one of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Text, and_, exists, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, aliased

from enc0re.models import CatalogTitle, Release, ReleaseSource, Sighting
from enc0re.variants import current_profile


def counts(release=Release):
    """SQL condition: `release` (the model or an alias of it) still counts.

    True unless every sighting pointing at it is withdrawn. Most releases have
    no withdrawn sighting, which a small partial index answers.
    """
    withdrawn, live = aliased(Sighting), aliased(Sighting)
    return or_(
        ~exists().where(withdrawn.release_id == release.id, withdrawn.withdrawn_at.is_not(None)),
        exists().where(live.release_id == release.id, live.withdrawn_at.is_(None)),
    )


def counts_sql(alias: str) -> str:
    """`counts()` for raw SQL, on the release table aliased `alias`."""
    return (
        f"(NOT EXISTS (SELECT 1 FROM sighting ws WHERE ws.release_id = {alias}.id"
        " AND ws.withdrawn_at IS NOT NULL)"
        f" OR EXISTS (SELECT 1 FROM sighting ls WHERE ls.release_id = {alias}.id"
        " AND ls.withdrawn_at IS NULL))"
    )


@dataclass
class ReleaseFilter:
    q: str | None = None  # title or release name contains
    media_type: str | None = None
    variant_key: str | None = None
    seen_on: str | None = None  # source name (slug)
    not_seen_on: str | None = None
    # Qualifier filters, `key=value` each ("cut=directors"); `key=` means the
    # release has no value for that qualifier (the plain variant).
    qualifiers: tuple[str, ...] = ()


@dataclass
class SeenOn:
    source: str
    source_label: str
    url: str | None
    published_at: datetime
    # The source withdrew it; the release still counts through another source.
    withdrawn: bool = False


@dataclass
class ReleaseRow:
    id: int
    media_type: str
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
    seen_on: list[SeenOn] = field(default_factory=list)


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


_HIDDEN_SEEN_ON_STATES = ("pending", "dismissed")


def _seen_on(source_name: str):
    return exists(
        select(Sighting.id)
        .join(ReleaseSource, ReleaseSource.id == Sighting.source_id)
        .where(
            Sighting.release_id == Release.id,
            Sighting.match_status.not_in(_HIDDEN_SEEN_ON_STATES),
            Sighting.withdrawn_at.is_(None),
            ReleaseSource.name == source_name,
        )
    )


def seen_on_map(db: Session, release_ids: list[int]) -> dict[int, list[SeenOn]]:
    """Each release's sightings as "seen on" entries, oldest first."""
    seen: dict[int, list[SeenOn]] = {}
    if not release_ids:
        return seen
    for release_id, name, label, url, published_at, withdrawn_at in db.execute(
        select(
            Sighting.release_id,
            ReleaseSource.name,
            ReleaseSource.label,
            Sighting.url,
            Sighting.published_at,
            Sighting.withdrawn_at,
        )
        .join(ReleaseSource, ReleaseSource.id == Sighting.source_id)
        .where(
            Sighting.release_id.in_(release_ids),
            Sighting.match_status.not_in(_HIDDEN_SEEN_ON_STATES),
        )
        .order_by(Sighting.published_at, Sighting.id)
    ):
        seen.setdefault(release_id, []).append(
            SeenOn(name, label, url, published_at, withdrawn_at is not None)
        )
    return seen


def releases_for_titles(
    db: Session, titles: list[tuple[str, int]], *, per_title: int = 12
) -> dict[tuple[str, int], list[ReleaseRow]]:
    """The newest `per_title` counting releases of each (media_type, tmdb_id), any season.

    Search results show these under each title, with where each was seen.
    """
    out: dict[tuple[str, int], list[ReleaseRow]] = {t: [] for t in titles}
    if not titles:
        return out
    ranked = (
        select(
            Release.id.label("id"),
            func.row_number()
            .over(
                partition_by=(Release.media_type, Release.tmdb_id),
                order_by=(
                    func.coalesce(Release.published_at, Release.first_seen_at).desc(),
                    Release.id.desc(),
                ),
            )
            .label("n"),
        )
        .where(tuple_(Release.media_type, Release.tmdb_id).in_(titles), counts())
        .subquery()
    )
    rows = db.scalars(
        select(Release)
        .join(ranked, ranked.c.id == Release.id)
        .where(ranked.c.n <= per_title)
        .order_by(ranked.c.n)
    ).all()
    seen = seen_on_map(db, [r.id for r in rows])
    profile = current_profile(db)
    for r in rows:
        out[(r.media_type, r.tmdb_id)].append(
            ReleaseRow(
                id=r.id,
                media_type=r.media_type,
                tmdb_id=r.tmdb_id,
                season_number=r.season_number,
                variant_key=r.variant_key,
                variant_label=profile.label_or_key(r.variant_key),
                title=r.title_snapshot,
                poster_path=None,
                name=r.name,
                group_tag=r.group_tag,
                published_at=r.published_at,
                first_seen_at=r.first_seen_at,
                seen_on=seen.get(r.id, []),
            )
        )
    return out


def list_releases(
    db: Session, f: ReleaseFilter, *, page: int, page_size: int
) -> tuple[int, list[ReleaseRow]]:
    """(total, one page of releases), newest first."""
    title = func.coalesce(CatalogTitle.title, Release.title_snapshot)
    where = [counts()]
    if f.q and f.q.strip():
        pattern = _like(f.q.strip())
        where.append(
            or_(
                title.ilike(pattern, escape="\\"),
                CatalogTitle.original_title.ilike(pattern, escape="\\"),
                Release.name.ilike(pattern, escape="\\"),
            )
        )
    if f.media_type:
        where.append(Release.media_type == f.media_type)
    # A base variant also finds its qualified releases ("2160p" finds
    # "2160p · Director's Cut"): every pair of the filter's key is in the release's.
    pairs = f.variant_key.split("|") if f.variant_key else []
    without: list[str] = []
    for q in f.qualifiers:
        key, _, value = q.partition("=")
        if value:
            pairs.append(f"{key}={value}")
        else:
            without.append(key)
    release_pairs = func.string_to_array(Release.variant_key, "|", type_=ARRAY(Text))
    if pairs:
        where.append(release_pairs.contains(pairs))
    for key in without:
        # No pair of the release's key starts with "key=".
        where.append(~("|" + Release.variant_key).contains(f"|{key}=", autoescape=True))
    if f.seen_on:
        where.append(_seen_on(f.seen_on))
    if f.not_seen_on:
        where.append(~_seen_on(f.not_seen_on))

    catalog = and_(
        CatalogTitle.media_type == Release.media_type, CatalogTitle.tmdb_id == Release.tmdb_id
    )
    total = db.scalar(
        select(func.count()).select_from(Release).outerjoin(CatalogTitle, catalog).where(*where)
    )
    rows = db.execute(
        select(Release, title.label("title"), CatalogTitle.poster_path)
        .outerjoin(CatalogTitle, catalog)
        .where(*where)
        .order_by(
            func.coalesce(Release.published_at, Release.first_seen_at).desc(), Release.id.desc()
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    seen = seen_on_map(db, [r.Release.id for r in rows])

    profile = current_profile(db)
    items = [
        ReleaseRow(
            id=r.id,
            media_type=r.media_type,
            tmdb_id=r.tmdb_id,
            season_number=r.season_number,
            variant_key=r.variant_key,
            variant_label=profile.label_or_key(r.variant_key),
            title=row_title,
            poster_path=poster,
            name=r.name,
            group_tag=r.group_tag,
            published_at=r.published_at,
            first_seen_at=r.first_seen_at,
            seen_on=seen.get(r.id, []),
        )
        for r, row_title, poster in rows
    ]
    return total, items
