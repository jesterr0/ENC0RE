//! Queue counts and ages for the manager overview (the Python core's
//! `enc0re.web.routes.overview`).

use axum::extract::State;
use axum::routing::get;
use axum::{Json, Router};
use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::Value;

use crate::error::ApiResult;
use crate::time::Ts;
use crate::tracker_requests::request_review_summary;
use crate::variants::review_items;
use crate::web::AppState;
use crate::web::routes::review::may_complete;
use crate::web::routes::source_jobs::online;
use crate::web::session::Manager;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/settings/overview/review-queues", get(review_queues))
        .route("/settings/overview/attention", get(attention))
}

#[derive(Serialize)]
struct QueueSummary {
    count: i64,
    oldest_at: Option<Ts>,
}

#[derive(Serialize)]
struct ReviewQueues {
    sightings: QueueSummary,
    requests: QueueSummary,
    claims: QueueSummary,
}

async fn review_queues(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<ReviewQueues>> {
    let mut db = state.pool.acquire().await?;
    let (sighting_count, oldest_sighting): (i64, Option<Ts>) =
        sqlx::query_as("SELECT count(*), min(ingested_at) FROM sighting WHERE match_status = 'unresolved'")
            .fetch_one(&mut *db)
            .await?;
    let (request_count, oldest_request) = request_review_summary(&mut db).await?;
    let claim_ids: Vec<i64> = review_items(&mut db).await?.into_iter().map(|item| item.claim_id).collect();
    let oldest_claim: Option<Ts> = if claim_ids.is_empty() {
        None
    } else {
        sqlx::query_scalar("SELECT min(created_at) FROM claim WHERE id = ANY($1)")
            .bind(&claim_ids)
            .fetch_one(&mut *db)
            .await?
    };
    Ok(Json(ReviewQueues {
        sightings: QueueSummary { count: sighting_count, oldest_at: oldest_sighting },
        requests: QueueSummary { count: request_count, oldest_at: oldest_request },
        claims: QueueSummary { count: claim_ids.len() as i64, oldest_at: oldest_claim },
    }))
}

/// What the header tells staff, on every page.
#[derive(Serialize)]
struct Attention {
    /// Members waiting for a decision on their claim; 0 for a manager who can't decide them.
    completion_requests: i64,
    /// Sightings that need review.
    sightings: i64,
    problems: Vec<Problem>,
}

/// An enabled source or consumer that isn't working.
#[derive(Serialize, Debug, PartialEq)]
struct Problem {
    source: String,
    message: String,
}

/// What is wrong with a source's own jobs, if anything. A source that never
/// reported jobs has none to fail.
fn job_problem(state: &Value, now: DateTime<Utc>) -> Option<String> {
    let jobs = state.get("jobs").and_then(Value::as_object).filter(|jobs| !jobs.is_empty())?;
    if !online(state, now) {
        return Some("adapter offline".into());
    }
    let mut failed: Vec<&str> = jobs
        .iter()
        .filter(|(_, job)| job["result"] == "failed")
        .map(|(key, job)| job["label"].as_str().unwrap_or(key))
        .collect();
    failed.sort_unstable();
    (!failed.is_empty()).then(|| format!("{} failed", failed.join(", ")))
}

async fn attention(State(state): State<AppState>, Manager(authed): Manager) -> ApiResult<Json<Attention>> {
    let mut db = state.pool.acquire().await?;
    let sightings: i64 = sqlx::query_scalar("SELECT count(*) FROM sighting WHERE match_status = 'unresolved'")
        .fetch_one(&mut *db)
        .await?;
    let completion_requests: i64 = if may_complete(&mut db, &authed.user).await? {
        sqlx::query_scalar("SELECT count(*) FROM claim WHERE state = 'active' AND completion_requested_at IS NOT NULL")
            .fetch_one(&mut *db)
            .await?
    } else {
        0
    };
    let sources: Vec<(String, Value)> =
        sqlx::query_as("SELECT label, job_state FROM release_source WHERE enabled ORDER BY name")
            .fetch_all(&mut *db)
            .await?;
    let now = Utc::now();
    let mut problems: Vec<Problem> = sources
        .into_iter()
        .filter_map(|(source, jobs)| job_problem(&jobs, now).map(|message| Problem { source, message }))
        .collect();
    // Down, or silent for longer than the report said it would stay current.
    let down: Vec<(String, String)> = sqlx::query_as(
        "SELECT coalesce(rs.label, c.label, c.name), e.label FROM extension_status e \
         LEFT JOIN release_source rs ON rs.id = e.source_id \
         LEFT JOIN consumer c ON c.name = e.consumer \
         WHERE coalesce(rs.enabled, c.enabled) \
           AND (e.state = 'down' OR e.reported_at < now() - e.ttl_seconds * interval '1 second') \
         ORDER BY 1, 2",
    )
    .fetch_all(&mut *db)
    .await?;
    problems.extend(down.into_iter().map(|(source, label)| Problem { source, message: format!("{label} down") }));
    Ok(Json(Attention { completion_requests, sightings, problems }))
}
