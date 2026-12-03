"""The group's recorded releases, for members (docs/scope/observe-only-sources.md).

One query serves the browser's Releases page and the read API's
`GET /api/v1/releases`; each declares its own response model.

A release is "seen on" a source when one of that source's sightings points at
it and a manager hasn't dismissed that sighting. Review-mode sightings point at
a release only once a manager confirms them, so they count only then.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Text, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from enc0re.models import CatalogTitle, Release, ReleaseSource, Sighting
from enc0re.variants import current_profile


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


def _seen_on(source_name: str):
    return exists(
        select(Sighting.id)
        .join(ReleaseSource, ReleaseSource.id == Sighting.source_id)
        .where(
            Sighting.release_id == Release.id,
            Sighting.match_status != "dismissed",
            ReleaseSource.name == source_name,
        )
    )


def list_releases(
    db: Session, f: ReleaseFilter, *, page: int, page_size: int
) -> tuple[int, list[ReleaseRow]]:
    """(total, one page of releases), newest first."""
    title = func.coalesce(CatalogTitle.title, Release.title_snapshot)
    where = []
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

    seen: dict[int, list[SeenOn]] = {}
    if rows:
        for release_id, name, label, url, published_at in db.execute(
            select(
                Sighting.release_id,
                ReleaseSource.name,
                ReleaseSource.label,
                Sighting.url,
                Sighting.published_at,
            )
            .join(ReleaseSource, ReleaseSource.id == Sighting.source_id)
            .where(
                Sighting.release_id.in_([r.Release.id for r in rows]),
                Sighting.match_status != "dismissed",
            )
            .order_by(Sighting.published_at, Sighting.id)
        ):
            seen.setdefault(release_id, []).append(SeenOn(name, label, url, published_at))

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
