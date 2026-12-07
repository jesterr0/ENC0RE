"""Title search over the catalog projection.

Matching works on `catalog_title.search_key`: the title and the original title,
each folded by the database function `enc0re_fold` (migration 0018) and joined
with "|". Folding lower-cases, drops accents, turns "&" into "and" and removes
everything that is not a letter or digit, spaces included. So "spider man",
"Spider-Man" and "spiderman" all find Spider-Man, "amelie" finds Amélie, and
"fast and furious" finds Fast & Furious. A trigram index serves the matches.

Ranking blends how well a title matches with how popular it is, so typing "the"
offers The Wire before an obscure film called "The", while "it" still finds It:

    score = ln(1 + popularity) - penalty
    penalty: whole title 0, title starts with the text 1, a word starts with
             it 1.5, anywhere else 2.5

Candidates are capped per kind of match (exact, then anywhere) by popularity
before ranking, which keeps common words like "the" fast on a 1.5M-title
catalog; the exact branch keeps short or obscure exact titles in reach.

A trailing year narrows ("new girl 2011", "Dune (2021)"): titles from that year
that match the text before it rank as if half a step better. Links and IDs look
the title up directly: a TMDB link ("themoviedb.org/tv/1100"), "tmdb:1100",
"tv/1100", an IMDb link or ID ("tt1826940").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from enc0re.releases import counts_sql

MAX_LIMIT = 50
# The fewest folded characters for a match anywhere in a title; below this only
# whole titles match ("It", "Up").
MIN_CONTAINS = 3
# Candidate caps per kind of match, before ranking.
EXACT_CANDIDATES = 50
CONTAINS_CANDIDATES = 200

_TMDB_LINK = re.compile(r"themoviedb\.org/(movie|tv)/(\d+)", re.I)
_TYPED_ID = re.compile(r"^\s*(movie|tv)\s*[/:]\s*(\d+)\s*$", re.I)
_TMDB_ID = re.compile(r"^\s*tmdb\s*[:#]?\s*(\d+)\s*$", re.I)
_IMDB_ID = re.compile(r"\b(tt\d{5,10})\b", re.I)
_TRAILING_YEAR = re.compile(r"^(.*?\S)[\s.]*[(\[]?((?:18|19|20|21)\d\d)[)\]]?\s*$")


@dataclass
class SearchHit:
    media_type: str
    tmdb_id: int
    title: str | None
    original_title: str | None
    release_date: date | None
    poster_path: str | None
    # Series only: TMDB's seasons, specials not counted.
    season_count: int | None
    # Active claims on the title, any season or variant.
    active_claims: int
    # Releases that count, any season or variant.
    releases: int
    # A manager blocked new claims on the whole title.
    blocked: bool


@dataclass(frozen=True)
class ParsedQuery:
    """What the search box held: a direct lookup, or text with an optional year."""

    text: str = ""
    # The text before a trailing year, and the year.
    base: str | None = None
    year: int | None = None
    media_type: str | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None


def parse(q: str) -> ParsedQuery:
    q = q.strip()
    if m := _TMDB_LINK.search(q):
        return ParsedQuery(media_type=m[1].lower(), tmdb_id=int(m[2]))
    if m := _TYPED_ID.match(q):
        return ParsedQuery(media_type=m[1].lower(), tmdb_id=int(m[2]))
    if m := _TMDB_ID.match(q):
        return ParsedQuery(tmdb_id=int(m[1]))
    if m := _IMDB_ID.search(q):
        return ParsedQuery(imdb_id=m[1].lower())
    if m := _TRAILING_YEAR.match(q):
        return ParsedQuery(text=q, base=m[1], year=int(m[2]))
    return ParsedQuery(text=q)


def _penalty(key: str) -> str:
    """SQL: how far row t is from matching the folded text `key` (NULL: no match)."""
    # Words of the title and original title, for "a word starts with it": each
    # folded character may be followed by spaces or punctuation in the title.
    # (\W, not [:alnum:]: text() would read ":alnum" as a bind parameter.)
    words = (
        "(' ' || replace(lower(public.unaccent('public.unaccent'::regdictionary,"
        " coalesce(t.title, '') || ' ' || coalesce(t.original_title, ''))), '&', 'and'))"
        " COLLATE pg_c_utf8"
    )
    word_start = rf"'[\W_]' || regexp_replace({key}, '(.)', '\1[\W_]*', 'g')"
    return f"""CASE
        WHEN split_part(t.search_key, '|', 1) = {key}
          OR split_part(t.search_key, '|', 2) = {key} THEN 0
        WHEN t.search_key LIKE {key} || '%' OR t.search_key LIKE '%|' || {key} || '%' THEN 1
        WHEN length({key}) >= {MIN_CONTAINS} AND {words} ~ ({word_start}) THEN 1.5
        WHEN length({key}) >= {MIN_CONTAINS} AND t.search_key LIKE '%' || {key} || '%' THEN 2.5
    END"""


def _state_columns() -> str:
    """SQL: claim, release and block state for a matched row t."""
    same = "x.media_type = t.media_type AND x.tmdb_id = t.tmdb_id"
    return f"""
        CASE WHEN t.media_type = 'tv' THEN
            (SELECT count(*) FROM catalog_season s
              WHERE s.series_id = t.tmdb_id AND s.season_number > 0) END AS season_count,
        (SELECT count(*) FROM claim x WHERE x.state = 'active' AND {same}) AS active_claims,
        (SELECT count(*) FROM release x WHERE {same} AND {counts_sql("x")}) AS releases,
        EXISTS (SELECT 1 FROM title_block x WHERE {same} AND x.season_number IS NULL) AS blocked"""


_COLUMNS = "t.media_type, t.tmdb_id, t.title, t.original_title, t.release_date, t.poster_path"


def _lookup_sql(p: ParsedQuery) -> tuple[str, dict]:
    if p.imdb_id is not None:
        where, params = "t.imdb_id = :imdb", {"imdb": p.imdb_id}
    else:
        where, params = "t.tmdb_id = :id", {"id": p.tmdb_id}
        if p.media_type is not None:
            where += " AND t.media_type = :mt"
            params["mt"] = p.media_type
    sql = f"""SELECT {_COLUMNS}, {_state_columns()}
        FROM catalog_title t
        WHERE {where} AND t.media_type = ANY(:mts)
        ORDER BY t.popularity DESC NULLS LAST, t.media_type
        LIMIT :limit"""
    return sql, params


def _text_sql(p: ParsedQuery) -> tuple[str, dict]:
    q = "enc0re_fold(:q)"
    params: dict = {"q": p.text}
    in_scope = "c.media_type = ANY(:mts)"
    branches = [
        f"""(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND length({q}) > 0
              AND (c.search_key LIKE {q} || '|%' OR c.search_key LIKE '%|' || {q})
            ORDER BY c.popularity DESC NULLS LAST LIMIT {EXACT_CANDIDATES})""",
        f"""(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND length({q}) >= {MIN_CONTAINS}
              AND c.search_key LIKE '%' || {q} || '%'
            ORDER BY c.popularity DESC NULLS LAST LIMIT {CONTAINS_CANDIDATES})""",
    ]
    penalty = _penalty(q)
    if p.base is not None:
        base = "enc0re_fold(:base)"
        params |= {"base": p.base, "year": p.year}
        year = "extract(year FROM {}.release_date) = :year"
        branches.append(
            f"""(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND {year.format("c")} AND length({base}) > 0
              AND c.search_key LIKE '%' || {base} || '%'
            ORDER BY c.popularity DESC NULLS LAST LIMIT {CONTAINS_CANDIDATES})"""
        )
        # least() skips NULL: a row from another year keeps the plain-text penalty.
        penalty = (
            f"least({penalty}, CASE WHEN {year.format('t')} THEN ({_penalty(base)}) - 0.5 END)"
        )
    sql = f"""
        WITH candidate AS ({" UNION ".join(branches)}),
        ranked AS (
            SELECT t.*, ln(1 + greatest(coalesce(t.popularity, 0), 0)) - ({penalty}) AS score
            FROM candidate JOIN catalog_title t USING (media_type, tmdb_id)
        )
        SELECT {_COLUMNS}, {_state_columns()}
        FROM ranked t
        WHERE t.score IS NOT NULL
        ORDER BY t.score DESC, t.popularity DESC NULLS LAST, t.tmdb_id, t.media_type
        LIMIT :limit"""
    return sql, params


def search_titles(db: Session, q: str, media_types: list[str], limit: int = 10) -> list[SearchHit]:
    """Titles matching the search box, best first. Empty for blank input."""
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    p = parse(q)
    if p.tmdb_id is not None or p.imdb_id is not None:
        sql, params = _lookup_sql(p)
    elif p.text:
        sql, params = _text_sql(p)
    else:
        return []
    params |= {"mts": media_types, "limit": limit}
    rows = db.execute(text(sql), params).mappings().all()
    return [SearchHit(**r) for r in rows]
