//! Storing what release sources send (the Python core's `enc0re.ingest`):
//! sightings and requests upserted a batch at a time, withdrawals with the 30%
//! guard, and the live item IDs a page at a time.
//!
//! Replay is safe: a row is keyed by (source, source_item_id) and only
//! rewritten when its content differs. A changed sighting goes back to the
//! matching queue unless it already completed a claim.

use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use super::contract::{self, IngestError, RequestRow, SightingRow};
use crate::auth::sha256_hex;
use crate::releases::counts_sql;

pub const MAX_BODY_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_ITEMS_PAGE: i64 = 5000;
/// Refuse, without `force`, a withdrawal of 3/10 of a source's live items or more.
const MASS_WITHDRAWAL: (i64, i64) = (3, 10);
/// Request lists are short: the guard applies only from this many live requests.
const MASS_WITHDRAWAL_MIN_REQUESTS: i64 = 20;

#[derive(Debug, Clone, FromRow)]
pub struct Source {
    pub id: i64,
    pub name: String,
    pub label: String,
    pub mode: String,
    pub enabled: bool,
    pub token_hash: String,
    pub checkpoint: Option<String>,
}

const SOURCE_COLUMNS: &str = "id, name, label, mode, enabled, token_hash, checkpoint";

pub type Result<T> = std::result::Result<T, Failure>;

/// A refusal for the source, or a database error.
#[derive(Debug)]
pub enum Failure {
    Refused(IngestError),
    Db(sqlx::Error),
}

impl From<IngestError> for Failure {
    fn from(e: IngestError) -> Self {
        Self::Refused(e)
    }
}

impl From<sqlx::Error> for Failure {
    fn from(e: sqlx::Error) -> Self {
        Self::Db(e)
    }
}

pub fn bad_token() -> IngestError {
    IngestError::new(401, "bad_token", "Missing or unknown source token.")
}

pub async fn find_source(db: &mut PgConnection, token: &str) -> sqlx::Result<Option<Source>> {
    if token.is_empty() {
        return Ok(None);
    }
    sqlx::query_as(&format!("SELECT {SOURCE_COLUMNS} FROM release_source WHERE token_hash = $1"))
        .bind(sha256_hex(token))
        .fetch_optional(db)
        .await
}

/// Revalidate the authorized token under a lock held through the write.
pub async fn lock_for_write(db: &mut PgConnection, source: &Source) -> Result<Source> {
    let current: Option<Source> = sqlx::query_as(&format!(
        "SELECT {SOURCE_COLUMNS} FROM release_source WHERE id = $1 AND token_hash = $2 FOR UPDATE"
    ))
    .bind(source.id)
    .bind(&source.token_hash)
    .fetch_optional(db)
    .await?;
    current.ok_or_else(|| bad_token().into())
}

fn require_enabled(source: &Source) -> Result<()> {
    if source.enabled {
        Ok(())
    } else {
        Err(IngestError::new(403, "source_disabled", "This source is disabled.").into())
    }
}

/// Inserted rows' count among those written (an unchanged row is not written).
fn tally(written: &[bool]) -> (usize, usize) {
    let created = written.iter().filter(|w| **w).count();
    (created, written.len() - created)
}

// ---------------------------------------------------------------- sightings

#[derive(Debug, Serialize)]
pub struct IngestResult {
    pub contract: String,
    pub accepted: usize,
    pub created: usize,
    pub updated: usize,
    pub unchanged: usize,
    pub checkpoint: Option<String>,
}

fn sighting_json(source_id: i64, r: &SightingRow) -> Value {
    json!({"source_id": source_id, "source_item_id": r.source_item_id, "raw_name": r.raw_name,
           "published_at": r.published_at, "url": r.url, "evidence": r.evidence,
           "external_ids": r.external_ids})
}

const SAME_CONTENT: &str = "(s.raw_name, s.published_at, s.url, s.evidence, s.external_ids) \
     IS NOT DISTINCT FROM (excluded.raw_name, excluded.published_at, excluded.url, \
     excluded.evidence, excluded.external_ids)";

fn upsert_sightings() -> String {
    let keep = |column: &str| {
        format!("{column} = CASE WHEN s.match_reason = 'completed' OR {SAME_CONTENT} THEN s.{column} END")
    };
    format!(
        "INSERT INTO sighting AS s \
             (source_id, source_item_id, raw_name, published_at, url, evidence, external_ids) \
         SELECT source_id, source_item_id, raw_name, published_at, url, evidence, external_ids \
         FROM jsonb_to_recordset($1::jsonb) AS r( \
             source_id bigint, source_item_id text, raw_name text, published_at timestamptz, \
             url text, evidence jsonb, external_ids jsonb) \
         ON CONFLICT (source_id, source_item_id) DO UPDATE SET \
             raw_name = excluded.raw_name, \
             published_at = excluded.published_at, \
             url = excluded.url, \
             evidence = excluded.evidence, \
             external_ids = excluded.external_ids, \
             updated_at = clock_timestamp(), \
             match_status = CASE WHEN s.match_reason = 'completed' THEN s.match_status ELSE 'pending' END, \
             match_reason = CASE WHEN s.match_reason = 'completed' THEN s.match_reason ELSE NULL END, \
             {}, {}, {}, \
             attempts = 0, next_attempt_at = NULL, last_error = NULL, withdrawn_at = NULL \
         WHERE NOT ({SAME_CONTENT}) OR s.withdrawn_at IS NOT NULL \
         RETURNING (xmax = 0) AS inserted",
        keep("confirmed_at"),
        keep("confirmed_by"),
        keep("resolved_evidence"),
    )
}

/// Validate and store one batch. The caller commits; on an error nothing is stored.
pub async fn submit(db: &mut PgConnection, source: &Source, payload: &Value) -> Result<IngestResult> {
    require_enabled(source)?;
    let batch = contract::parse_batch(payload)?;
    let rows: Vec<Value> = batch.sightings.iter().map(|r| sighting_json(source.id, r)).collect();
    let written: Vec<bool> =
        sqlx::query_scalar(&upsert_sightings()).bind(Value::Array(rows)).fetch_all(&mut *db).await?;
    let (created, updated) = tally(&written);
    let checkpoint: Option<String> = sqlx::query_scalar(
        "UPDATE release_source SET last_batch_at = now(), last_batch_size = $2, \
         checkpoint = CASE WHEN $3 THEN $4 ELSE checkpoint END \
         WHERE id = $1 RETURNING checkpoint",
    )
    .bind(source.id)
    .bind(batch.sightings.len() as i32)
    .bind(batch.checkpoint.is_some())
    .bind(&batch.checkpoint)
    .fetch_one(&mut *db)
    .await?;
    let accepted = batch.sightings.len();
    Ok(IngestResult {
        contract: batch.contract,
        accepted,
        created,
        updated,
        unchanged: accepted - written.len(),
        checkpoint,
    })
}

// ---------------------------------------------------------------- withdrawals

#[derive(Debug, Serialize)]
pub struct WithdrawalResult {
    pub contract: String,
    pub withdrawn: usize,
    pub unknown: usize,
    pub already_withdrawn: usize,
}

#[derive(FromRow)]
struct Known {
    id: i64,
    live: bool,
    release_id: Option<i64>,
}

/// Which table a withdrawal or listing is about.
#[derive(Clone, Copy)]
pub enum Items {
    Sightings,
    Requests,
}

impl Items {
    fn table(self) -> &'static str {
        match self {
            Self::Sightings => "sighting",
            Self::Requests => "tracker_request",
        }
    }
}

fn unique(ids: Vec<String>) -> Vec<String> {
    let mut out: Vec<String> = Vec::with_capacity(ids.len());
    for id in ids {
        if !out.contains(&id) {
            out.push(id);
        }
    }
    out
}

pub async fn live_count(db: &mut PgConnection, source_id: i64, items: Items) -> sqlx::Result<i64> {
    sqlx::query_scalar(&format!(
        "SELECT count(*) FROM {} WHERE source_id = $1 AND withdrawn_at IS NULL",
        items.table()
    ))
    .bind(source_id)
    .fetch_one(db)
    .await
}

async fn check_mass_withdrawal(
    db: &mut PgConnection,
    source: &Source,
    force: bool,
    n: usize,
    items: Items,
    minimum: i64,
) -> Result<()> {
    let total = live_count(db, source.id, items).await?;
    let (share, of) = MASS_WITHDRAWAL;
    let n = n as i64;
    if !force && total >= minimum && n * of >= total * share {
        return Err(IngestError::new(
            409,
            "mass_withdrawal",
            format!(
                "This would withdraw {n} of the source's {total} live items ({}% or more). \
                 Send \"force\": true if that is right.",
                share * 100 / of
            ),
        )
        .with("live", total)
        .with("requested", n)
        .into());
    }
    Ok(())
}

/// Mark items the source's tracker no longer has. The caller commits.
pub async fn withdraw(db: &mut PgConnection, source: &Source, payload: &Value, items: Items) -> Result<WithdrawalResult> {
    require_enabled(source)?;
    let body = contract::parse_withdrawal(payload)?;
    let ids = unique(body.source_item_ids);
    // One withdrawal per source at a time, so the guard counts what is there.
    sqlx::query("SELECT id FROM release_source WHERE id = $1 FOR UPDATE").bind(source.id).execute(&mut *db).await?;
    let release = match items {
        Items::Sightings => "release_id",
        Items::Requests => "NULL::bigint AS release_id",
    };
    let rows: Vec<Known> = sqlx::query_as(&format!(
        "SELECT id, withdrawn_at IS NULL AS live, {release} FROM {} \
         WHERE source_id = $1 AND source_item_id = ANY($2)",
        items.table()
    ))
    .bind(source.id)
    .bind(&ids)
    .fetch_all(&mut *db)
    .await?;
    let live: Vec<&Known> = rows.iter().filter(|r| r.live).collect();
    let result = WithdrawalResult {
        contract: body.contract,
        withdrawn: live.len(),
        unknown: ids.len() - rows.len(),
        already_withdrawn: rows.len() - live.len(),
    };
    if live.is_empty() {
        return Ok(result);
    }
    let minimum = match items {
        Items::Sightings => 0,
        Items::Requests => MASS_WITHDRAWAL_MIN_REQUESTS,
    };
    check_mass_withdrawal(db, source, body.force, live.len(), items, minimum).await?;
    let live_ids: Vec<i64> = live.iter().map(|r| r.id).collect();
    match items {
        Items::Sightings => {
            // Leaves review and the matching queue; a matched one keeps its outcome.
            sqlx::query(
                "UPDATE sighting SET withdrawn_at = now(), updated_at = now(), \
                 match_reason = CASE WHEN match_status IN ('pending', 'unresolved') THEN 'withdrawn' ELSE match_reason END, \
                 match_detail = CASE WHEN match_status IN ('pending', 'unresolved') THEN NULL ELSE match_detail END, \
                 claim_id = CASE WHEN match_status IN ('pending', 'unresolved') THEN NULL ELSE claim_id END, \
                 match_status = CASE WHEN match_status IN ('pending', 'unresolved') THEN 'ignored' ELSE match_status END \
                 WHERE id = ANY($1)",
            )
            .bind(&live_ids)
            .execute(&mut *db)
            .await?;
            let mut releases: Vec<i64> = live.iter().filter_map(|r| r.release_id).collect();
            releases.sort_unstable();
            releases.dedup();
            note_withdrawn_completions(db, source, &releases).await?;
        }
        Items::Requests => {
            sqlx::query("UPDATE tracker_request SET withdrawn_at = now(), updated_at = now() WHERE id = ANY($1)")
                .bind(&live_ids)
                .execute(&mut *db)
                .await?;
        }
    }
    Ok(result)
}

/// A completed claim whose release just stopped counting gets a history entry.
/// The claim stays completed; a manager can still act by hand.
async fn note_withdrawn_completions(db: &mut PgConnection, source: &Source, release_ids: &[i64]) -> sqlx::Result<()> {
    if release_ids.is_empty() {
        return Ok(());
    }
    sqlx::query(&format!(
        "INSERT INTO claim_event (claim_id, kind, reason) \
         SELECT c.id, 'withdrawn', concat_ws(' ', 'Release', NULLIF(r.name, ''), $2) \
         FROM release r JOIN claim c ON c.completed_release_id = r.id AND c.state = 'completed' \
         WHERE r.id = ANY($1) AND NOT {} ORDER BY c.id",
        counts_sql("r")
    ))
    .bind(release_ids)
    .bind(format!("withdrawn from {}.", source.label))
    .execute(db)
    .await?;
    Ok(())
}

// ---------------------------------------------------------------- live items

#[derive(Debug, Serialize)]
pub struct ItemsPage {
    pub contract: String,
    pub source_item_ids: Vec<String>,
    pub next_cursor: Option<String>,
}

/// One page of the source's live `source_item_id`s, in a stable order. The
/// cursor is opaque to the adapter (today: the last row's id).
pub async fn live_items(
    db: &mut PgConnection,
    source: &Source,
    cursor: Option<&str>,
    limit: i64,
    items: Items,
) -> Result<ItemsPage> {
    let mut after = 0i64;
    if let Some(cursor) = cursor.filter(|c| !c.is_empty()) {
        let digits = cursor.chars().all(|c| c.is_ascii_digit());
        match cursor.parse::<i64>() {
            Ok(n) if digits && cursor.len() <= 19 => after = n,
            // 19 digits past i64::MAX fail the Python core's query (a 500): refused here.
            _ => return Err(IngestError::new(422, "invalid_cursor", "The cursor is not one this core gave out.").into()),
        }
    }
    let limit = limit.clamp(1, MAX_ITEMS_PAGE);
    let rows: Vec<(i64, String)> = sqlx::query_as(&format!(
        "SELECT id, source_item_id FROM {} WHERE source_id = $1 AND withdrawn_at IS NULL AND id > $2 \
         ORDER BY id LIMIT $3",
        items.table()
    ))
    .bind(source.id)
    .bind(after)
    .bind(limit + 1)
    .fetch_all(db)
    .await?;
    let more = rows.len() as i64 > limit;
    let rows = &rows[..rows.len().min(limit as usize)];
    Ok(ItemsPage {
        contract: contract::SUPPORTED_CONTRACTS[contract::SUPPORTED_CONTRACTS.len() - 1].to_owned(),
        source_item_ids: rows.iter().map(|r| r.1.clone()).collect(),
        next_cursor: if more { rows.last().map(|r| r.0.to_string()) } else { None },
    })
}

// ---------------------------------------------------------------- requests

#[derive(Debug, Serialize)]
pub struct RequestResult {
    pub contract: String,
    pub accepted: usize,
    pub created: usize,
    pub updated: usize,
    pub unchanged: usize,
}

fn request_json(source_id: i64, r: &RequestRow) -> Value {
    json!({"source_id": source_id, "source_item_id": r.source_item_id, "name": r.name, "url": r.url,
           "requested_at": r.requested_at, "status": r.status, "claimed_on_tracker": r.claimed_on_tracker,
           "reward_amount": r.reward_amount, "reward_unit": r.reward_unit,
           "evidence": r.evidence, "external_ids": r.external_ids})
}

/// A changed request is matched again and leaves a manager's dismissal behind;
/// `opened_at` moves when it becomes open (one `request.opened` per opening).
const UPSERT_REQUESTS: &str = "\
    INSERT INTO tracker_request AS q \
        (source_id, source_item_id, name, url, requested_at, status, claimed_on_tracker, \
         reward_amount, reward_unit, evidence, external_ids, opened_at) \
    SELECT source_id, source_item_id, name, url, requested_at, status, claimed_on_tracker, \
           CAST(reward_amount AS numeric), reward_unit, evidence, external_ids, \
           CASE WHEN status = 'open' THEN now() END \
    FROM jsonb_to_recordset($1::jsonb) AS r( \
        source_id bigint, source_item_id text, name text, url text, requested_at timestamptz, \
        status text, claimed_on_tracker boolean, reward_amount text, reward_unit text, \
        evidence jsonb, external_ids jsonb) \
    ON CONFLICT (source_id, source_item_id) DO UPDATE SET \
        name = excluded.name, url = excluded.url, requested_at = excluded.requested_at, \
        status = excluded.status, claimed_on_tracker = excluded.claimed_on_tracker, \
        reward_amount = excluded.reward_amount, reward_unit = excluded.reward_unit, \
        evidence = excluded.evidence, external_ids = excluded.external_ids, \
        updated_at = now(), \
        opened_at = CASE WHEN excluded.status = 'open' AND q.status <> 'open' THEN now() ELSE q.opened_at END, \
        match_status = 'pending', match_reason = NULL, match_detail = NULL, \
        attempts = 0, next_attempt_at = NULL, last_error = NULL, \
        dismissed_at = NULL, dismissed_by = NULL, withdrawn_at = NULL \
    WHERE (q.name, q.url, q.requested_at, q.status, q.claimed_on_tracker, q.reward_amount, \
           q.reward_unit, q.evidence, q.external_ids) \
        IS DISTINCT FROM \
        (excluded.name, excluded.url, excluded.requested_at, excluded.status, \
         excluded.claimed_on_tracker, excluded.reward_amount, excluded.reward_unit, \
         excluded.evidence, excluded.external_ids) \
        OR q.withdrawn_at IS NOT NULL \
    RETURNING (xmax = 0) AS inserted";

/// Validate and store one batch of requests. Leaves the checkpoint alone.
pub async fn submit_requests(db: &mut PgConnection, source: &Source, payload: &Value) -> Result<RequestResult> {
    require_enabled(source)?;
    let batch = contract::parse_requests(payload)?;
    let rows: Vec<Value> = batch.requests.iter().map(|r| request_json(source.id, r)).collect();
    let written: Vec<bool> =
        sqlx::query_scalar(UPSERT_REQUESTS).bind(Value::Array(rows)).fetch_all(&mut *db).await?;
    let (created, updated) = tally(&written);
    let accepted = batch.requests.len();
    Ok(RequestResult { contract: batch.contract, accepted, created, updated, unchanged: accepted - written.len() })
}
