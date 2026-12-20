//! Matching for tracker requests (the Python core's `enc0re.matching.requests`,
//! docs/scope/request-sources.md, "Matching").
//!
//! A request is read like a sighting up to the variant, without the group-tag
//! check and without any claim: the result is the unit it asks for.
//!
//! 1. media identity   a manager's `title_set` first, else TMDb ID, else IMDb ID
//! 2. scope            a movie, or one season; an episode counts for its season
//! 3. variant          one fit -> that variant; nothing known or several fits ->
//!    the whole title or season (variant NULL); a variant the profile doesn't
//!    have -> review
//!
//! Requests never touch claims.

use std::collections::BTreeMap;

use chrono::{DateTime, Duration, Utc};
use serde_json::{Map, Value, json};
use sqlx::{PgConnection, PgPool};

use super::decide::{Projection, identity, project_evidence, read_name, titles, tolerance};
use super::parser::Evidence;
use super::queue::{BATCH, MAX_ATTEMPTS};
use crate::outbox::{iso, publish_event};
use crate::releases::counts_sql;
use crate::settings;
use crate::variants::{Profile, current_profile};

/// What a matched request says about its variant.
pub const REASONS_MATCHED: &[(&str, &str)] = &[
    ("variant", "Asks for one variant."),
    ("whole_unit", "The name doesn't pick one variant; asks for the whole title or season."),
];

#[derive(Clone, Debug)]
pub struct RequestDecision {
    /// matched or unresolved.
    pub status: &'static str,
    pub reason: &'static str,
    pub evidence: Evidence,
    pub detail: Option<String>,
    pub media_type: Option<String>,
    pub tmdb_id: Option<i64>,
    pub season_number: Option<i32>,
    pub episode_number: Option<i32>,
    /// None: any variant of the title or season.
    pub variant_key: Option<String>,
}

#[derive(sqlx::FromRow)]
pub struct RequestFacts {
    pub id: i64,
    pub name: String,
    pub evidence: Value,
    pub external_ids: Value,
    pub title_set: Option<Value>,
}

fn review(reason: &'static str, evidence: &Evidence, detail: Option<String>) -> RequestDecision {
    RequestDecision {
        status: "unresolved",
        reason,
        evidence: evidence.clone(),
        detail,
        media_type: None,
        tmdb_id: None,
        season_number: None,
        episode_number: None,
        variant_key: None,
    }
}

pub async fn decide_request(db: &mut PgConnection, req: &RequestFacts, profile: &Profile) -> sqlx::Result<RequestDecision> {
    let adapter = Some(&req.evidence);
    let mut evidence = read_name(profile, &req.name, adapter, &[]);

    // 1. media identity
    let given = req.title_set.as_ref().filter(|g| settings::truthy(g));
    let (media_type, tmdb_id) = match given {
        Some(g) => (g["media_type"].as_str().unwrap_or_default().to_owned(), g["tmdb_id"].as_i64().unwrap_or_default()),
        None => match identity(db, &req.external_ids).await? {
            Ok(found) => found,
            Err(problem) => return Ok(review(problem, &evidence, None)),
        },
    };
    let names = titles(db, &media_type, tmdb_id).await?;
    if !names.is_empty() {
        evidence = read_name(profile, &req.name, adapter, &names);
    } else if given.is_some() {
        return Ok(review("unknown_title", &evidence, Some("The title a manager set is not in the catalog.".into())));
    }

    // 2. scope
    let episode_of = |e: &Evidence| if e.scope.as_deref() == Some("episode") { e.episode.map(|n| n as i32) } else { None };
    let (season, episode) = if media_type == "movie" {
        if let Some(scope) = evidence.scope.as_deref().filter(|s| *s != "movie") {
            return Ok(review("scope_conflict", &evidence, Some(format!("A movie, but the name says {scope}."))));
        }
        (None, None)
    } else if let Some(n) = given.and_then(|g| g.get("season_number")).and_then(Value::as_i64) {
        (Some(n as i32), episode_of(&evidence))
    } else {
        match evidence.scope.as_deref() {
            Some("multi_season") => return Ok(review("multi_season", &evidence, None)),
            Some("movie") => {
                return Ok(review("scope_conflict", &evidence, Some("A series, but the source says movie.".into())));
            }
            _ => {}
        }
        match (evidence.scope.as_ref(), evidence.season) {
            (Some(_), Some(n)) => (Some(n as i32), episode_of(&evidence)),
            _ => return Ok(review("unknown_scope", &evidence, None)),
        }
    };
    let scopes = settings::enabled_scopes(&mut *db).await?;
    if !settings::media_type_scope(&media_type).is_some_and(|s| scopes.iter().any(|e| e == s)) {
        return Ok(review("scope_disabled", &evidence, None));
    }

    // 3. variant: nothing known, or several fits, means the whole unit. The
    // profile's layers don't narrow a request: "DV HDR10" asks for either.
    let variant = match project_evidence(profile, &evidence, false) {
        Projection::None => {
            return Ok(review("variant_not_claimable", &evidence, Some("The group doesn't encode this variant.".into())));
        }
        Projection::Ok(key) => Some(key),
        _ => None,
    };
    Ok(RequestDecision {
        status: "matched",
        reason: if variant.is_some() { "variant" } else { "whole_unit" },
        evidence,
        detail: None,
        media_type: Some(media_type),
        tmdb_id: Some(tmdb_id),
        season_number: season,
        episode_number: episode,
        variant_key: variant,
    })
}

/// Match one pending request in the caller's transaction; None when it isn't
/// pending any more.
pub async fn process_request(db: &mut PgConnection, request_id: i64) -> sqlx::Result<Option<RequestDecision>> {
    let req: Option<RequestFacts> = sqlx::query_as(
        "SELECT id, name, evidence, external_ids, title_set FROM tracker_request \
         WHERE id = $1 AND match_status = 'pending' AND withdrawn_at IS NULL FOR UPDATE SKIP LOCKED",
    )
    .bind(request_id)
    .fetch_optional(&mut *db)
    .await?;
    let Some(req) = req else { return Ok(None) };
    let profile = current_profile(db).await?;
    let d = decide_request(db, &req, &profile).await?;
    sqlx::query(
        "UPDATE tracker_request SET match_status = $2, match_reason = $3, match_detail = $4, parsed = $5, \
         media_type = $6, tmdb_id = $7, season_number = $8, episode_number = $9, variant_key = $10, \
         matched_at = now(), last_error = NULL WHERE id = $1",
    )
    .bind(req.id)
    .bind(d.status)
    .bind(d.reason)
    .bind(&d.detail)
    .bind(d.evidence.to_json())
    .bind(&d.media_type)
    .bind(d.tmdb_id)
    .bind(d.season_number)
    .bind(d.episode_number)
    .bind(&d.variant_key)
    .execute(db)
    .await?;
    Ok(Some(d))
}

// ---------------------------------------------------------------- fulfilment

/// Clear marks whose release no longer fits, then set new ones. Returns
/// (cleared, set). A request is covered by a counting release on its unit
/// published after the request, minus the matching tolerance.
pub async fn refresh_fulfilment(db: &mut PgConnection) -> sqlx::Result<(u64, u64)> {
    let cleared = sqlx::query(&format!(
        "UPDATE tracker_request q SET fulfilled_release_id = NULL, fulfilled_at = NULL \
         WHERE q.fulfilled_release_id IS NOT NULL AND NOT EXISTS ( \
           SELECT 1 FROM release r WHERE r.id = q.fulfilled_release_id AND {} \
             AND r.media_type = q.media_type AND r.tmdb_id = q.tmdb_id \
             AND r.season_number IS NOT DISTINCT FROM q.season_number \
             AND (q.variant_key IS NULL OR r.variant_key = q.variant_key))",
        counts_sql("r")
    ))
    .execute(&mut *db)
    .await?
    .rows_affected();
    let seconds = tolerance(db).await?.num_microseconds().unwrap_or(0) as f64 / 1e6;
    let marked = sqlx::query(&format!(
        "UPDATE tracker_request q SET fulfilled_release_id = f.release_id, fulfilled_at = now() \
         FROM (SELECT q2.id AS request_id, ( \
             SELECT r.id FROM release r \
             WHERE r.media_type = q2.media_type AND r.tmdb_id = q2.tmdb_id \
               AND r.season_number IS NOT DISTINCT FROM q2.season_number \
               AND (q2.variant_key IS NULL OR r.variant_key = q2.variant_key) \
               AND r.published_at >= q2.requested_at - make_interval(secs => $1) \
               AND {} \
             ORDER BY r.published_at, r.id LIMIT 1) AS release_id \
           FROM tracker_request q2 \
           WHERE q2.fulfilled_release_id IS NULL AND q2.match_status = 'matched' AND q2.withdrawn_at IS NULL) f \
         WHERE q.id = f.request_id AND f.release_id IS NOT NULL",
        counts_sql("r")
    ))
    .bind(seconds)
    .execute(db)
    .await?
    .rows_affected();
    Ok((cleared, marked))
}

// ---------------------------------------------------------------- queue

async fn record_failure(pool: &PgPool, request_id: i64, error: &str) -> sqlx::Result<()> {
    let error: String = error.chars().take(2000).collect();
    sqlx::query(
        "UPDATE tracker_request SET attempts = attempts + 1, last_error = $2, \
         match_status = CASE WHEN attempts + 1 >= $3 THEN 'unresolved' ELSE match_status END, \
         match_reason = CASE WHEN attempts + 1 >= $3 THEN 'error' ELSE match_reason END, \
         next_attempt_at = CASE WHEN attempts + 1 >= $3 THEN NULL \
             ELSE now() + make_interval(secs => 30 * power(2, greatest(attempts, 0))) END \
         WHERE id = $1 AND match_status = 'pending'",
    )
    .bind(request_id)
    .bind(error)
    .bind(MAX_ATTEMPTS)
    .execute(pool)
    .await?;
    Ok(())
}

/// Match due pending requests, oldest first; returns reason counts.
pub async fn process_pending_requests(pool: &PgPool) -> sqlx::Result<BTreeMap<String, usize>> {
    let ids: Vec<i64> = sqlx::query_scalar(
        "SELECT id FROM tracker_request WHERE match_status = 'pending' AND withdrawn_at IS NULL \
         AND (next_attempt_at IS NULL OR next_attempt_at <= now()) ORDER BY id LIMIT $1",
    )
    .bind(BATCH as i64)
    .fetch_all(pool)
    .await?;
    let mut reasons = BTreeMap::new();
    for rid in ids {
        let result = async {
            let mut tx = pool.begin().await?;
            let d = process_request(&mut tx, rid).await?;
            tx.commit().await?;
            Ok::<_, sqlx::Error>(d)
        }
        .await;
        match result {
            Ok(Some(d)) => *reasons.entry(d.reason.to_owned()).or_default() += 1,
            Ok(None) => {}
            Err(e) => {
                tracing::error!("matching request {rid} failed: {e}");
                record_failure(pool, rid, &format!("DatabaseError: {e}")).await?;
                *reasons.entry("failed".to_owned()).or_default() += 1;
            }
        }
    }
    Ok(reasons)
}

/// Match every live request again (after a profile, parser or group change).
/// A manager's dismissal stays; so do `title_set` and fulfilment marks.
pub async fn requeue_requests(db: &mut PgConnection) -> sqlx::Result<u64> {
    Ok(sqlx::query(
        "UPDATE tracker_request SET match_status = 'pending', match_reason = NULL, match_detail = NULL, \
         attempts = 0, next_attempt_at = NULL, last_error = NULL \
         WHERE withdrawn_at IS NULL AND match_status <> 'dismissed'",
    )
    .execute(db)
    .await?
    .rows_affected())
}

// ---------------------------------------------------------------- announcing

/// A request first seen open this long after it was asked for is not announced.
const ANNOUNCE_MAX_AGE_DAYS: i64 = 3;

#[derive(sqlx::FromRow)]
struct Opened {
    id: i64,
    source_id: i64,
    name: String,
    url: Option<String>,
    requested_at: DateTime<Utc>,
    claimed_on_tracker: Option<bool>,
    reward_amount: Option<f64>,
    reward_unit: Option<String>,
    match_status: String,
    media_type: Option<String>,
    tmdb_id: Option<i64>,
    season_number: Option<i32>,
    episode_number: Option<i32>,
    variant_key: Option<String>,
    fulfilled_release_id: Option<i64>,
}

/// Send `request.opened` for requests whose current opening wasn't announced
/// yet, once matched. Returns (sent, skipped): skipped when already filled or
/// older than three days. The mark commits with the event.
pub async fn announce_opened(db: &mut PgConnection) -> sqlx::Result<(usize, usize)> {
    let now: DateTime<Utc> = sqlx::query_scalar("SELECT now()").fetch_one(&mut *db).await?;
    let rows: Vec<Opened> = sqlx::query_as(
        "SELECT id, source_id, name, url, requested_at, claimed_on_tracker, reward_amount::float8 AS reward_amount, \
                reward_unit, match_status, media_type, tmdb_id, season_number, episode_number, variant_key, \
                fulfilled_release_id \
         FROM tracker_request WHERE status = 'open' AND withdrawn_at IS NULL \
           AND match_status IN ('matched', 'unresolved') AND opened_at IS NOT NULL \
           AND (opened_announced_at IS NULL OR opened_announced_at < opened_at) \
         ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED",
    )
    .bind(BATCH as i64)
    .fetch_all(&mut *db)
    .await?;
    if rows.is_empty() {
        return Ok((0, 0));
    }
    let profile = current_profile(db).await?;
    let (mut sent, mut skipped) = (0, 0);
    for q in rows {
        sqlx::query("UPDATE tracker_request SET opened_announced_at = $2 WHERE id = $1")
            .bind(q.id)
            .bind(now)
            .execute(&mut *db)
            .await?;
        if q.fulfilled_release_id.is_some() || now - q.requested_at > Duration::days(ANNOUNCE_MAX_AGE_DAYS) {
            skipped += 1;
            continue;
        }
        let (source_name, source_label): (String, String) =
            sqlx::query_as("SELECT name, label FROM release_source WHERE id = $1")
                .bind(q.source_id)
                .fetch_one(&mut *db)
                .await?;
        let work = if q.match_status == "matched" {
            let title: Option<String> =
                sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
                    .bind(&q.media_type)
                    .bind(q.tmdb_id)
                    .fetch_optional(&mut *db)
                    .await?;
            json!({
                "media_type": q.media_type, "tmdb_id": q.tmdb_id, "title": title,
                "season_number": q.season_number, "episode_number": q.episode_number,
                "variant_key": q.variant_key,
                "variant_label": q.variant_key.as_deref().map(|k| profile.label_or_key(k)),
                "path": format!("/title/{}/{}", q.media_type.as_deref().unwrap_or("None"),
                                q.tmdb_id.map_or("None".to_owned(), |t| t.to_string())),
            })
        } else {
            Value::Null
        };
        let reward = match (q.reward_amount, q.reward_unit.as_deref().filter(|u| !u.is_empty())) {
            (Some(amount), Some(unit)) => json!({"amount": amount, "unit": unit}),
            _ => Value::Null,
        };
        let mut sections = Map::new();
        sections.insert(
            "request".into(),
            json!({
                "id": q.id, "source": {"name": source_name, "label": source_label}, "name": q.name,
                "url": q.url, "requested_at": iso(Some(&q.requested_at)),
                "claimed_on_tracker": q.claimed_on_tracker, "reward": reward,
            }),
        );
        sections.insert("work".into(), work);
        publish_event(db, "request.opened", None, sections).await?;
        sent += 1;
    }
    Ok((sent, skipped))
}
