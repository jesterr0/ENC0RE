//! The sighting queue: which sightings the worker (re)matches, and retries
//! (the Python core's `enc0re.matching.queue`).
//!
//! Each sighting is processed in its own transaction and locked FOR UPDATE
//! SKIP LOCKED, so several workers can drain the queue at once. A sighting
//! whose processing fails is retried with backoff; after MAX_ATTEMPTS it goes
//! to review with reason `error`.

use std::collections::{BTreeMap, HashSet};

use sqlx::{PgConnection, PgPool};

use super::apply::process_sighting;

pub const MAX_ATTEMPTS: i32 = 5;
const BASE_DELAY_SECONDS: i64 = 30;
pub const BATCH: usize = 200;

/// Send sightings back to matching, e.g. after a parser fix (`enc0re reparse`).
/// A completed or withdrawn sighting is never requeued; a dismissed one only
/// when "dismissed" is listed.
pub async fn requeue(db: &mut PgConnection, statuses: &[&str]) -> sqlx::Result<u64> {
    let statuses: Vec<String> = statuses.iter().map(|s| (*s).to_owned()).collect();
    let done = sqlx::query(
        "UPDATE sighting SET match_status = 'pending', match_reason = NULL, match_detail = NULL, \
         attempts = 0, next_attempt_at = NULL, last_error = NULL \
         WHERE match_status = ANY($1) AND withdrawn_at IS NULL \
         AND (match_reason IS NULL OR match_reason <> 'completed')",
    )
    .bind(&statuses)
    .execute(&mut *db)
    .await?;
    // Requests read the same profile and parser: match them again too.
    super::requests::requeue_requests(db).await?;
    Ok(done.rows_affected())
}

/// Match again what was recorded without a claim but now has one: a claim edited
/// after its release came out. Only a release published after the claim was made
/// counts, and only sightings that may complete a claim are requeued. Each
/// leaves `no_active_claim` when it is matched, so this runs on every pass.
pub async fn requeue_newly_claimed(pool: &PgPool) -> sqlx::Result<u64> {
    // SKIP LOCKED: a row an adapter is writing waits for the next pass.
    let done = sqlx::query(
        "UPDATE sighting SET match_status = 'pending', match_reason = NULL, match_detail = NULL, \
         attempts = 0, next_attempt_at = NULL, last_error = NULL \
         WHERE id IN (SELECT s.id FROM claim c \
             JOIN release r ON r.media_type = c.media_type AND r.tmdb_id = c.tmdb_id \
                 AND coalesce(r.season_number, -1) = coalesce(c.season_number, -1) \
                 AND r.variant_key = c.variant_key \
             JOIN sighting s ON s.release_id = r.id \
             JOIN release_source src ON src.id = s.source_id \
             WHERE c.state = 'active' AND s.match_status = 'matched' AND s.match_reason = 'no_active_claim' \
                 AND s.withdrawn_at IS NULL AND s.published_at > c.created_at \
                 AND (s.confirmed_at IS NOT NULL OR (src.mode = 'trusted' AND src.enabled)) \
             FOR UPDATE OF s SKIP LOCKED)",
    )
    .execute(pool)
    .await?;
    Ok(done.rows_affected())
}

#[derive(Debug, Default)]
pub struct QueueStats {
    pub processed: usize,
    pub failed: usize,
    pub reasons: BTreeMap<String, usize>,
}

async fn due_ids(pool: &PgPool, limit: usize, after: i64, blocked: &HashSet<i64>) -> sqlx::Result<Vec<(i64, i64)>> {
    let blocked: Vec<i64> = blocked.iter().copied().collect();
    sqlx::query_as(
        "SELECT id, source_id FROM sighting WHERE id > $1 AND NOT (source_id = ANY($2)) \
         AND match_status = 'pending' AND withdrawn_at IS NULL \
         AND (next_attempt_at IS NULL OR next_attempt_at <= now()) ORDER BY id LIMIT $3",
    )
    .bind(after)
    .bind(&blocked)
    .bind(limit as i64)
    .fetch_all(pool)
    .await
}

/// No sighting is due for matching (one waiting for a retry isn't due).
pub async fn caught_up(pool: &PgPool) -> sqlx::Result<bool> {
    Ok(due_ids(pool, 1, 0, &HashSet::new()).await?.is_empty())
}

async fn record_failure(pool: &PgPool, sighting_id: i64, error: &str) -> sqlx::Result<()> {
    let error: String = error.chars().take(2000).collect();
    sqlx::query(
        "UPDATE sighting SET attempts = attempts + 1, last_error = $2, \
         match_status = CASE WHEN attempts + 1 >= $3 THEN 'unresolved' ELSE match_status END, \
         match_reason = CASE WHEN attempts + 1 >= $3 THEN 'error' ELSE match_reason END, \
         next_attempt_at = CASE WHEN attempts + 1 >= $3 THEN NULL \
             ELSE now() + make_interval(secs => $4 * power(2, greatest(attempts, 0))) END \
         WHERE id = $1 AND match_status = 'pending'",
    )
    .bind(sighting_id)
    .bind(error)
    .bind(MAX_ATTEMPTS)
    .bind(BASE_DELAY_SECONDS as f64)
    .execute(pool)
    .await?;
    Ok(())
}

/// One sighting in its own transaction. Ok(None): its source is busy.
async fn process_one(pool: &PgPool, sighting_id: i64, source_id: i64) -> sqlx::Result<Option<Option<&'static str>>> {
    let mut tx = pool.begin().await?;
    // Take the source lock before the sighting, as adapter writes do.
    let locked: Option<i64> =
        sqlx::query_scalar("SELECT id FROM release_source WHERE id = $1 FOR SHARE SKIP LOCKED")
            .bind(source_id)
            .fetch_optional(&mut *tx)
            .await?;
    if locked.is_none() {
        return Ok(None);
    }
    let decision = process_sighting(&mut tx, sighting_id).await?;
    tx.commit().await?;
    Ok(Some(decision.map(|d| d.reason)))
}

/// Match due pending sightings, oldest first. Safe to run in several workers.
pub async fn process_pending(pool: &PgPool, limit: usize) -> sqlx::Result<QueueStats> {
    let mut stats = QueueStats::default();
    let mut blocked = HashSet::new();
    let mut after = 0;
    let mut remaining = limit;
    while remaining > 0 {
        let due = due_ids(pool, remaining, after, &blocked).await?;
        if due.is_empty() {
            break;
        }
        for (sid, source_id) in due {
            after = sid;
            if blocked.contains(&source_id) {
                continue;
            }
            match process_one(pool, sid, source_id).await {
                Ok(None) => {
                    // Backfill the batch from other sources.
                    blocked.insert(source_id);
                    continue;
                }
                Ok(Some(Some(reason))) => {
                    stats.processed += 1;
                    *stats.reasons.entry(reason.to_owned()).or_default() += 1;
                }
                Ok(Some(None)) => {}
                Err(e) => {
                    tracing::error!("matching sighting {sid} failed: {e}");
                    record_failure(pool, sid, &format!("DatabaseError: {e}")).await?;
                    stats.failed += 1;
                }
            }
            remaining -= 1;
        }
    }
    Ok(stats)
}
