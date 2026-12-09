# 0001 — Catalog boundary

**Status:** Accepted, 2026-12-01 (milestone 0).
**Decision:** The claims database keeps a small, indexed **local projection** of the TMDB-Service catalog and joins it to local claim and release state. The worker refreshes the projection from TMDB-Service on a schedule. The web process never queries TMDB-Service.

## Context

TMDB-Service (https://github.com/jessielw/TMDB-Service, v1.4.0) has no read API. Its REST API only triggers sync jobs. Consumers read its PostgreSQL tables directly. Three facts about it shape this decision:

1. A full sweep builds staging tables and **renames them over** the live `movie*` and `series*` tables, then drops the old ones. Anything attached to those tables from outside (views, foreign keys, extra indexes) is lost or blocks the swap.
2. It creates only primary keys on the tables we read. There is no index on `*_genres_assoc.genre_id` or on `series_seasons.series_id`.
3. One TMDB-Service database is meant to be shared by several installations, so installation-local claim tables do not belong inside it.

## Options measured

| | Option | Topology it supports |
| --- | --- | --- |
| A | Claims tables as a schema inside the TMDB-Service database, joined directly. | Bundled only |
| A+ | Same as A, plus the three indexes TMDB-Service lacks. | Bundled only, and needs TMDB-Service changes |
| B | Local projection in the claims database, refreshed by streaming `COPY` from TMDB-Service. | Bundled and external mirror |
| C | Claims database reads TMDB-Service tables through `postgres_fdw`. | Bundled and external mirror |

## Method

- Spike code: `spike/01_tmdb_catalog.sql` (synthetic catalog) and `spike/run_spike.py` (benchmark). Re-run with `uv run spike/run_spike.py` after loading the SQL into database `spike_tmdb`.
- Catalog: 1,000,000 movies, 200,000 series, 1,165,786 seasons (about 2–3× real TMDB, as a worst case), real TMDB genre IDs with a skewed distribution, about 1.8 genres per title. Movie and series IDs overlap numerically on purpose.
- Local state: 37,328 release variants biased toward popular titles, 31,600 claims (1,252 active). Variants `res=1080p` and `res=2160p`.
- Machine: Windows 11, 16 threads, 64 GB RAM, PostgreSQL 19 with default settings (`shared_buffers` 128 MB, `work_mem` 4 MB). Same cluster for both databases, so option C has no network latency. A real remote mirror makes C slower.
- Each query: one warm-up, then the median of 5 runs. Page size 50.

## Results (ms)

| Query | A | A+ | B | C |
| --- | ---: | ---: | ---: | ---: |
| tv Drama needs 1080p, page 1 | 122.5 | 51.1 | **2.0** | 339.7 |
| tv Drama needs 1080p, page 20 | 122.3 | 55.5 | **41.2** | 337.7 |
| tv Drama needs 1080p, page 200 | 142.3 | **97.1** | 131.3 | 387.4 |
| tv Drama needs 1080p, total count | 118.3 | **102.6** | 104.9 | 316.7 |
| tv Western needs 1080p, page 1 | 78.3 | **33.8** | 47.9 | 128.2 |
| tv Drama has 1080p, needs 2160p (Suggestions) | 95.2 | **30.0** | 44.4 | 964.1 |
| movie Drama needs 2160p, page 1 | 1,440.3 | 1,402.7 | **1.9** | 500.0 |
| movie Drama needs 2160p, page 200 | 1,454.2 | 1,404.9 | **146.2** | 632.8 |
| movie Thriller 2000–2010 needs 2160p, page 1 | 70.1 | 65.6 | **4.3** | 141.7 |
| movie all needs 1080p, page 1 | 107.2 | 108.7 | **1.7** | 431.3 |
| movie all needs 1080p, total count | 72.3 | 65.8 | 101.5 | 378.0 |

**Correctness:** all four options returned identical rows for every query, including the overlapping movie and series IDs.

**Projection refresh (B):** 20.0 s for a full refresh (6.7 s copy, 13.3 s index and analyze, 0.04 s swap). The projection takes 503 MB at this scale.

Query plans are in `spike/results/plans/`.

## Why B

- **Fastest where it matters.** First pages, which are what members see, return in 2–5 ms. That holds because a `(media_type, popularity DESC, tmdb_id)` index lets PostgreSQL walk titles in display order and stop after 50 matches. Options A and C cannot have that index without changing TMDB-Service.
- **Works in both topologies.** It doesn't matter whether TMDB-Service is bundled or an external shared mirror.
- **Survives outages.** If TMDB-Service is down or mid-sweep, Browse keeps working on the last projection, and claims are unaffected.
- **No TMDB-Service changes required.** It only needs read access to existing tables.
- **A is ruled out regardless of speed.** It puts installation data inside a shared service database, and the full-sweep table swap breaks anything attached to those tables.
- **C is slower everywhere and gets worse over a network.**

## The interface

The worker reads these TMDB-Service tables and columns, read-only, with `COPY (SELECT …) TO STDOUT`:

| Table | Columns |
| --- | --- |
| `movie` | `id, title, original_title, release_date, original_language, popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average, status, runtime, origin_country` |
| `series` | `id, name, original_name, first_air_date, original_language, popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average, status, number_of_episodes, origin_country, type, last_air_date` |
| `series_seasons` | `series_id, season_number, air_date, episode_count, name` |
| `movie_genres`, `series_genres` | `id, name` |
| `movie_genres_assoc` | `movie_id, genre_id` |
| `series_genres_assoc` | `series_id, genre_id` |
| `movie_release_dates` (Suggestions, optional) | `movie_id, type, release_date` |
| `series_last_episode_to_air`, `series_next_episode_to_air` (Suggestions, optional) | Last episode columns are `id, season_number, episode_number, episode_type, air_date`. Next episode columns are `id, season_number`. Joined through `series.last_episode_to_air_id` and `series.next_episode_to_air_id`. |

- **Required TMDB-Service version:** 1.4.0 or later (these tables are unchanged since 1.2). 1.5.0 or later adds `series_episode_groups` and `series_episode_group_parts` (decision 0002); with an older version the catalog copy leaves the episode-group projection empty.
- **Title search:** the claims database needs the `pg_trgm` and `unaccent` extensions (both trusted, so the database owner creates them; migration 0018 does). The projection's `search_key` column is generated on the claims side from `title` and `original_title`, so TMDB-Service needs no search support (`enc0re.catalog.search`).
- **Connection:** the claims app takes a separate `CATALOG_DATABASE_URL`. Operators should give it a role that has `SELECT` on these tables and nothing else.
- **Refresh logic:** in the claims app (`backend/src/claims/catalog/sync.py`), not in TMDB-Service.

**Suggested TMDB-Service follow-up (not blocking).** Publish a versioned read-only view schema (for example `read_v1`) that is recreated in its "finalize" step after each sweep. The claims app would then depend on a documented contract instead of internal table names. Until then, the column list above is the contract.

## Behavior

- **First sync.** A fresh installation has an empty projection. The setup screen and the manager dashboard show "Catalog syncing". Browse returns an empty result with that notice. The worker starts a full refresh as soon as a catalog URL is configured.
- **Scheduled refresh.** Full refresh by default once a day (setting `catalog_refresh_cron`), plus a manager "Refresh now" action. A refresh builds new tables and swaps them in one transaction, so readers never see a half-built catalog.
- **Failed refresh.** The previous projection stays in place. The worker records the error and time. The manager dashboard shows the last successful refresh and the last error.
- **Provider downtime.** Same as a failed refresh. Browse works on stale data, and claims, history, and matching are unaffected.
- **Suggestions.** Movies need a dated digital or physical release in any region. Seasons need an aired finale with a matching episode count, an aired final episode on an ended or canceled series, or evidence that a later season has aired. An upcoming episode in the same season rules it out. Partial mirrors can use later-season dates without episode summaries. If movie release dates are unavailable, the movie queue shows a metadata notice. The availability migration schedules a catalog refresh.
- **Ranking.** Open tracker requests come first, followed by verified dates from the last 90 days and older titles ordered by TMDB popularity. Older unrequested titles need at least 10 TMDB votes. Any counting group release or active claim for the movie or season takes it out of the queue.
- **Claims never depend on the projection being current.** Claims and releases store their own title identity (`media_type`, `tmdb_id`, `season_number`) and a display-name snapshot. A title that later disappears from TMDB keeps its claim history readable. Claims have no foreign key into the projection, because the projection is replaced on every refresh.
- **Freshness.** Claim and release state is local, so it is visible on the very next query after a claim or sighting. Only catalog metadata (new titles, popularity order) lags, by up to one refresh interval.

## Follow-ups found during the spike

- **Deep pages.** With `OFFSET` pagination, page 200 costs about 130–150 ms and grows linearly. Acceptable for now. Switch Browse to keyset pagination (cursor on `popularity, tmdb_id, season_number`) if members page deeply.
- **Rare genres.** A rare-genre first page (48 ms) walks many popular titles before finding matches. Watch this case if more filters are added. A `(media_type, genre_id, tmdb_id)` lookup driving the plan is the likely fix.
- **Real data.** Re-run the spike against a real TMDB-Service database once one is reachable. Real data has about half the seasons, so the numbers should improve.
