//! Refresh the local catalog projection from TMDB-Service (the Python core's
//! `enc0re.catalog.sync`, docs/reference/decisions/0001-catalog-boundary.md):
//!
//! 1. Build `<table>_new` copies, stream rows from TMDB-Service with COPY.
//! 2. Add primary keys and indexes under temporary names, then ANALYZE.
//! 3. In one short transaction, drop the old tables, rename the new ones, and
//!    rename their indexes to the canonical names.
//!
//! Readers never see a half-built catalog. If anything fails, the previous
//! projection stays and the error is recorded in `catalog_sync_state`.

use std::sync::LazyLock;
use std::time::{Duration as StdDuration, Instant};

use anyhow::Context;
use chrono::{DateTime, Duration, Utc};
use futures_util::StreamExt;
use sqlx::{Connection, PgConnection};

use crate::settings;

pub const SYNC_LOCK_ID: i64 = 7_340_003;
/// Refuse to replace a catalog with one that lost more than half its titles;
/// that is almost always a broken or half-loaded source.
const MIN_KEEP_RATIO: f64 = 0.5;
/// How long to wait for TMDB-Service's database. Without it an unreachable
/// host blocks the worker loop.
const CONNECT_TIMEOUT: StdDuration = StdDuration::from_secs(10);
/// A copy that receives nothing for this long has lost its source. The
/// Python core relies on TCP keepalives (about a minute), which sqlx does not
/// expose; the wait is longer here because a sorted source query sends its
/// first row only once the sort is done.
const IDLE_TIMEOUT: StdDuration = StdDuration::from_secs(300);
const SWAP_ATTEMPTS: u64 = 5;

pub struct ProjectionTable {
    pub name: &'static str,
    columns: &'static str,
    source_sql: String,
    /// (canonical name, definition) for the primary key and every index.
    /// Must match the schema in migrations/.
    pub primary_key: (&'static str, &'static str),
    pub indexes: &'static [(&'static str, &'static str)],
    /// Source tables older or partial TMDB-Service mirrors may not have.
    optional_sources: &'static [&'static str],
    fallback_sql: Option<String>,
}

const COUNTRIES: &str = "left(nullif(regexp_replace(upper(origin_country), '[^A-Z,]', '', 'g'), ''), 64)";

/// TMDB-Service occasionally holds duplicate season numbers. Use the same row
/// for Browse and for Suggestions' readiness checks.
const SEASONS_SQL: &str = "
    SELECT DISTINCT ON (series_id, season_number)
           series_id, season_number, name, air_date::date AS air_date, episode_count
    FROM series_seasons
    WHERE series_id IS NOT NULL AND season_number IS NOT NULL
    ORDER BY series_id, season_number, id
";

fn season_boundaries_sql() -> String {
    format!(
        "
    SELECT *, min(air_date) OVER (
        PARTITION BY series_id ORDER BY season_number
        ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING
    ) AS later_season_on
    FROM ({SEASONS_SQL}) s
    WHERE season_number > 0
"
    )
}

pub static PROJECTION_TABLES: LazyLock<Vec<ProjectionTable>> = LazyLock::new(|| {
    let boundaries = season_boundaries_sql();
    vec![
        ProjectionTable {
            name: "catalog_title",
            columns: "media_type, tmdb_id, title, original_title, release_date, original_language, \
                      popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average, status, \
                      runtime, episode_count, origin_country, series_type, last_air_date",
            // origin_country arrives as "US" or "['US', 'GB']"; keep "US,GB".
            // search_key is generated on our side.
            source_sql: format!(
                "
            SELECT 'movie', id, title, original_title, release_date::date, original_language,
                   popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average,
                   status, runtime, NULL::integer, {COUNTRIES}, NULL, NULL::date
            FROM movie
            UNION ALL
            SELECT 'tv', id, name, original_name, first_air_date::date, original_language,
                   popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average,
                   status, NULL::integer, number_of_episodes, {COUNTRIES}, left(type, 64),
                   last_air_date::date
            FROM series"
            ),
            primary_key: ("pk_catalog_title", "(media_type, tmdb_id)"),
            indexes: &[
                ("ix_catalog_title_browse", "(media_type, popularity DESC NULLS LAST, tmdb_id)"),
                // Matching resolves sightings that only carry an IMDb ID.
                ("ix_catalog_title_imdb_id", "(imdb_id)"),
                // Title search.
                ("ix_catalog_title_search_key", "USING gin (search_key gin_trgm_ops)"),
            ],
            optional_sources: &[],
            fallback_sql: None,
        },
        ProjectionTable {
            name: "catalog_genre",
            columns: "media_type, id, name",
            source_sql: "
            SELECT 'movie', id, name FROM movie_genres
            UNION ALL
            SELECT 'tv', id, name FROM series_genres"
                .into(),
            primary_key: ("pk_catalog_genre", "(media_type, id)"),
            indexes: &[],
            optional_sources: &[],
            fallback_sql: None,
        },
        ProjectionTable {
            name: "catalog_title_genre",
            columns: "media_type, genre_id, tmdb_id",
            source_sql: "
            SELECT 'movie', genre_id, movie_id FROM movie_genres_assoc
            UNION ALL
            SELECT 'tv', genre_id, series_id FROM series_genres_assoc"
                .into(),
            primary_key: ("pk_catalog_title_genre", "(media_type, genre_id, tmdb_id)"),
            indexes: &[],
            optional_sources: &[],
            fallback_sql: None,
        },
        ProjectionTable {
            name: "catalog_season",
            columns: "series_id, season_number, name, air_date, episode_count",
            source_sql: SEASONS_SQL.into(),
            primary_key: ("pk_catalog_season", "(series_id, season_number)"),
            indexes: &[],
            optional_sources: &[],
            fallback_sql: None,
        },
        ProjectionTable {
            name: "catalog_movie_availability",
            columns: "tmdb_id, digital_on, physical_on",
            source_sql: "
            SELECT movie_id,
                   (min(release_date) FILTER (WHERE type = 4))::date AS digital_on,
                   (min(release_date) FILTER (WHERE type = 5))::date AS physical_on
            FROM movie_release_dates
            WHERE movie_id IS NOT NULL AND release_date IS NOT NULL AND type IN (4, 5)
            GROUP BY movie_id"
                .into(),
            primary_key: ("pk_catalog_movie_availability", "(tmdb_id)"),
            indexes: &[],
            optional_sources: &["movie_release_dates"],
            fallback_sql: None,
        },
        ProjectionTable {
            name: "catalog_season_availability",
            columns: "series_id, season_number, ready_on, finale_known",
            source_sql: format!(
                "
            WITH readiness AS (
                SELECT s.series_id, s.season_number,
                       CASE WHEN last.season_number = s.season_number
                                AND last.episode_number = s.episode_count
                                AND last.air_date::date >= s.air_date
                                AND (last.episode_type IN ('finale', 'series_finale')
                                     OR t.status IN ('Ended', 'Canceled'))
                            THEN last.air_date::date END AS finale_on,
                       CASE WHEN s.later_season_on > s.air_date THEN s.later_season_on END
                           AS next_season_on
                FROM ({boundaries}) s JOIN series t ON t.id = s.series_id
                LEFT JOIN series_last_episode_to_air last ON last.id = t.last_episode_to_air_id
                LEFT JOIN series_next_episode_to_air upcoming ON upcoming.id = t.next_episode_to_air_id
                WHERE s.episode_count > 0 AND upcoming.season_number IS DISTINCT FROM s.season_number
            )
            SELECT series_id, season_number, coalesce(finale_on, next_season_on) AS ready_on,
                   finale_on IS NOT NULL AS finale_known
            FROM readiness WHERE finale_on IS NOT NULL OR next_season_on IS NOT NULL"
            ),
            primary_key: ("pk_catalog_season_availability", "(series_id, season_number)"),
            indexes: &[],
            optional_sources: &["series_last_episode_to_air", "series_next_episode_to_air"],
            fallback_sql: Some(format!(
                "
            SELECT series_id, season_number, later_season_on AS ready_on, false AS finale_known
            FROM ({boundaries}) s
            WHERE episode_count > 0 AND later_season_on > air_date"
            )),
        },
        ProjectionTable {
            name: "catalog_episode_group_part",
            columns: "part_id, series_id, group_id, group_name, group_type, part_order, name, \
                      episode_count, first_season_number, first_episode_number, last_season_number, \
                      last_episode_number, air_date",
            source_sql: "
            SELECT p.id, g.series_id, g.id, g.name, g.type, p.part_order, p.name,
                   p.episode_count, p.first_season_number, p.first_episode_number,
                   p.last_season_number, p.last_episode_number, p.air_date::date
            FROM series_episode_group_parts p
            JOIN series_episode_groups g ON g.id = p.group_id
            WHERE g.series_id IS NOT NULL"
                .into(),
            primary_key: ("pk_catalog_episode_group_part", "(part_id)"),
            indexes: &[("ix_catalog_episode_group_part_series_id", "(series_id)")],
            // Added in TMDB-Service's episode-groups change (decision 0002).
            optional_sources: &["series_episode_groups", "series_episode_group_parts"],
            fallback_sql: None,
        },
    ]
});

/// What one refresh copied.
#[derive(Debug)]
pub struct Stats {
    pub titles: i64,
    pub seasons: i64,
    pub seconds: f64,
}

/// When the worker refreshes the catalog next: now when a manager asked,
/// else the interval after the last attempt (at most 30 minutes after a failure).
pub async fn next_run(
    db: &mut PgConnection,
    requested_at: Option<DateTime<Utc>>,
    last_success_at: Option<DateTime<Utc>>,
    last_error_at: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> sqlx::Result<DateTime<Utc>> {
    if requested_at.is_some() {
        return Ok(now);
    }
    let Some(last_attempt) = last_success_at.into_iter().chain(last_error_at).max() else {
        return Ok(now);
    };
    let hours = settings::get(db, "catalog.refresh_interval_hours").await?.as_f64().unwrap_or(6.0);
    let minutes = |m: f64| Duration::microseconds((m * 60_000_000.0).round() as i64);
    if last_error_at == Some(last_attempt) {
        return Ok(last_attempt + minutes((hours * 60.0).min(30.0)));
    }
    Ok(last_attempt + minutes(hours * 60.0))
}

/// True when a manager asked for a refresh, or the interval has elapsed.
pub async fn refresh_due(db: &mut PgConnection, now: DateTime<Utc>) -> sqlx::Result<bool> {
    type Row = (Option<DateTime<Utc>>, Option<DateTime<Utc>>, Option<DateTime<Utc>>);
    let (requested, success, error): Row =
        sqlx::query_as("SELECT requested_at, last_success_at, last_error_at FROM catalog_sync_state WHERE id = 1")
            .fetch_one(&mut *db)
            .await?;
    Ok(next_run(db, requested, success, error, now).await? <= now)
}

/// Run one full refresh. Ok(None): another refresh holds the lock. A failure
/// is recorded in `catalog_sync_state` and returned.
pub async fn refresh_catalog(claims_url: &str, catalog_url: &str) -> anyhow::Result<Option<Stats>> {
    if catalog_url.is_empty() {
        anyhow::bail!("ENC0RE_CATALOG_DATABASE_URL is not set.");
    }
    // Its own connection: the advisory lock belongs to the session.
    let mut dst = PgConnection::connect(claims_url).await.context("connecting to ENC0RE_DATABASE_URL")?;
    let got_lock: bool =
        sqlx::query_scalar("SELECT pg_try_advisory_lock($1)").bind(SYNC_LOCK_ID).fetch_one(&mut dst).await?;
    if !got_lock {
        tracing::info!(target: "enc0re.catalog.sync", "catalog refresh already running elsewhere; skipping");
        return Ok(None);
    }
    let outcome = locked_refresh(&mut dst, catalog_url).await;
    sqlx::query("SELECT pg_advisory_unlock($1)").bind(SYNC_LOCK_ID).execute(&mut dst).await?;
    outcome.map(Some)
}

async fn locked_refresh(dst: &mut PgConnection, catalog_url: &str) -> anyhow::Result<Stats> {
    sqlx::query("UPDATE catalog_sync_state SET last_started_at = $1 WHERE id = 1")
        .bind(Utc::now())
        .execute(&mut *dst)
        .await?;
    let stats = match refresh(dst, catalog_url).await {
        Ok(stats) => stats,
        Err(err) => {
            drop_new_tables(dst).await?;
            let message: String = format!("{err:#}").chars().take(2000).collect();
            sqlx::query(
                "UPDATE catalog_sync_state SET last_error_at = $1, last_error = $2, requested_at = NULL WHERE id = 1",
            )
            .bind(Utc::now())
            .bind(message)
            .execute(&mut *dst)
            .await?;
            return Err(err);
        }
    };
    sqlx::query(
        "UPDATE catalog_sync_state SET last_success_at = $1, last_error = NULL, last_error_at = NULL, \
         requested_at = NULL, title_count = $2, season_count = $3, duration_seconds = $4 WHERE id = 1",
    )
    .bind(Utc::now())
    .bind(stats.titles)
    .bind(stats.seasons)
    .bind(stats.seconds)
    .execute(&mut *dst)
    .await?;
    Ok(stats)
}

async fn drop_new_tables(dst: &mut PgConnection) -> sqlx::Result<()> {
    for t in PROJECTION_TABLES.iter() {
        sqlx::raw_sql(&format!("DROP TABLE IF EXISTS {}_new", t.name)).execute(&mut *dst).await?;
    }
    Ok(())
}

async fn connect_source(catalog_url: &str) -> anyhow::Result<PgConnection> {
    match tokio::time::timeout(CONNECT_TIMEOUT, PgConnection::connect(catalog_url)).await {
        Ok(conn) => conn.context("connecting to ENC0RE_CATALOG_DATABASE_URL"),
        Err(_) => anyhow::bail!("timed out connecting to ENC0RE_CATALOG_DATABASE_URL"),
    }
}

async fn refresh(dst: &mut PgConnection, catalog_url: &str) -> anyhow::Result<Stats> {
    let started = Instant::now();
    drop_new_tables(dst).await?;

    let mut src = connect_source(catalog_url).await?;
    // A consistent snapshot across all source tables, read-only.
    sqlx::raw_sql("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY").execute(&mut src).await?;
    for t in PROJECTION_TABLES.iter() {
        // UNLOGGED while loading (fast), switched to LOGGED before the swap.
        // INCLUDING GENERATED: catalog_title.search_key is computed as rows load.
        sqlx::raw_sql(&format!(
            "CREATE UNLOGGED TABLE {0}_new (LIKE {0} INCLUDING DEFAULTS INCLUDING GENERATED)",
            t.name
        ))
        .execute(&mut *dst)
        .await?;
        let mut missing = Vec::new();
        for source in t.optional_sources {
            let readable: Option<bool> = sqlx::query_scalar("SELECT has_table_privilege(to_regclass($1), 'SELECT')")
                .bind(source)
                .fetch_one(&mut src)
                .await?;
            if readable != Some(true) {
                missing.push(*source);
            }
        }
        let source_sql = if missing.is_empty() { Some(&t.source_sql) } else { t.fallback_sql.as_ref() };
        if !missing.is_empty() {
            tracing::info!(target: "enc0re.catalog.sync", "catalog source cannot read {} for {}", missing.join(", "), t.name);
        }
        let Some(source_sql) = source_sql else { continue };
        copy_table(&mut src, dst, &format!("COPY ({source_sql}) TO STDOUT"), &format!("COPY {}_new ({}) FROM STDIN", t.name, t.columns))
            .await
            .with_context(|| format!("copying {}", t.name))?;
    }
    sqlx::raw_sql("ROLLBACK").execute(&mut src).await?;
    drop(src);

    for t in PROJECTION_TABLES.iter() {
        let (pk_name, pk_cols) = t.primary_key;
        let mut sql = format!("ALTER TABLE {0}_new ADD CONSTRAINT {pk_name}__new PRIMARY KEY {pk_cols};", t.name);
        for (ix_name, ix_cols) in t.indexes {
            sql += &format!("CREATE INDEX {ix_name}__new ON {}_new {ix_cols};", t.name);
        }
        sql += &format!("ALTER TABLE {0}_new SET LOGGED; ANALYZE {0}_new;", t.name);
        sqlx::raw_sql(&sql).execute(&mut *dst).await?;
    }

    let titles: i64 = sqlx::query_scalar("SELECT count(*) FROM catalog_title_new").fetch_one(&mut *dst).await?;
    let seasons: i64 = sqlx::query_scalar("SELECT count(*) FROM catalog_season_new").fetch_one(&mut *dst).await?;
    let current: i64 = sqlx::query_scalar("SELECT count(*) FROM catalog_title").fetch_one(&mut *dst).await?;
    if current > 0 && (titles as f64) < current as f64 * MIN_KEEP_RATIO {
        anyhow::bail!(
            "New catalog has {titles} titles, less than half of the current {current}. Keeping the current catalog."
        );
    }

    swap(dst).await?;
    Ok(Stats { titles, seasons, seconds: (started.elapsed().as_secs_f64() * 100.0).round() / 100.0 })
}

async fn copy_table(src: &mut PgConnection, dst: &mut PgConnection, read: &str, write: &str) -> anyhow::Result<()> {
    let mut writer = dst.copy_in_raw(write).await?;
    let mut reader = match src.copy_out_raw(read).await {
        Ok(reader) => reader,
        Err(err) => {
            writer.abort("source failed").await.ok();
            return Err(err.into());
        }
    };
    loop {
        let chunk = match tokio::time::timeout(IDLE_TIMEOUT, reader.next()).await {
            Ok(Some(Ok(chunk))) => chunk,
            Ok(None) => break,
            Ok(Some(Err(err))) => {
                writer.abort("source failed").await.ok();
                return Err(err.into());
            }
            Err(_) => {
                writer.abort("source stalled").await.ok();
                anyhow::bail!("the catalog source sent nothing for {} seconds", IDLE_TIMEOUT.as_secs());
            }
        };
        writer.send(chunk).await?;
    }
    writer.finish().await?;
    Ok(())
}

fn is_lock_timeout(err: &sqlx::Error) -> bool {
    // 55P03: lock_not_available.
    err.as_database_error().and_then(|e| e.code()).is_some_and(|c| c == "55P03")
}

/// Swap in one transaction. Retries if readers hold locks too long.
async fn swap(dst: &mut PgConnection) -> anyhow::Result<()> {
    let mut sql = String::from("SET LOCAL lock_timeout = '5s';");
    for t in PROJECTION_TABLES.iter() {
        let (pk_name, _) = t.primary_key;
        sql += &format!(
            "DROP TABLE {0}; ALTER TABLE {0}_new RENAME TO {0}; ALTER TABLE {0} RENAME CONSTRAINT {pk_name}__new TO {pk_name};",
            t.name
        );
        for (ix_name, _) in t.indexes {
            sql += &format!("ALTER INDEX {ix_name}__new RENAME TO {ix_name};");
        }
    }
    for attempt in 1..=SWAP_ATTEMPTS {
        let mut tx = dst.begin().await?;
        match sqlx::raw_sql(&sql).execute(&mut *tx).await {
            Ok(_) => {
                tx.commit().await?;
                return Ok(());
            }
            Err(err) if is_lock_timeout(&err) => {
                tx.rollback().await?;
                tracing::warn!(target: "enc0re.catalog.sync", "catalog swap waited too long for locks (attempt {attempt})");
                tokio::time::sleep(StdDuration::from_secs(attempt)).await;
            }
            Err(err) => return Err(err.into()),
        }
    }
    anyhow::bail!("Could not acquire locks to swap the catalog tables.")
}
