//! Queue counts and ages for the manager overview (the Python core's
//! `enc0re.web.routes.overview`).

use axum::extract::State;
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;

use crate::error::ApiResult;
use crate::time::Ts;
use crate::tracker_requests::request_review_summary;
use crate::variants::review_items;
use crate::web::AppState;
use crate::web::session::Manager;

pub fn router() -> Router<AppState> {
    Router::new().route("/settings/overview/review-queues", get(review_queues))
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
