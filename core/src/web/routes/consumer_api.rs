//! The completion consumer HTTP API, contract 2.0
//! (docs/reference/contracts/completion-event.md).
//!
//! Authenticated by a per-consumer bearer token, never by a cookie, so these
//! routes sit outside the CSRF-protected cookie API, beside the ingest API.

use axum::body::Bytes;
use axum::extract::{FromRequestParts, State};
use axum::http::header::AUTHORIZATION;
use axum::http::request::Parts;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde_json::{Value, json};

use crate::consumers::{self, AckResult, Consumer};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::contract::IngestError;
use crate::logs;
use crate::ops::{self, Reporter, StatusError};
use crate::web::AppState;
use crate::web::extract::{QueryParams, query_int};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/api/consumer/v2/consumer", get(who_am_i))
        .route("/api/consumer/v2/events", get(events))
        .route("/api/consumer/v2/acks", post(acks))
        .route("/api/consumer/v2/status", post(post_status))
        .route("/api/consumer/v2/logs", post(post_logs))
}

/// Status reports are small; log batches may be up to 256 KB, as a source's.
const MAX_STATUS_BYTES: usize = 64 * 1024;

/// The consumer whose bearer token came with the request.
pub struct AuthedConsumer(pub Consumer);

impl FromRequestParts<AppState> for AuthedConsumer {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let header = parts.headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).unwrap_or("");
        let (scheme, token) = header.split_once(' ').unwrap_or((header, ""));
        if !scheme.eq_ignore_ascii_case("bearer") {
            return Err(consumers::bad_token().into());
        }
        let mut db = state.pool.acquire().await?;
        match consumers::find(&mut db, token.trim()).await? {
            Some(consumer) => Ok(AuthedConsumer(consumer)),
            None => Err(consumers::bad_token().into()),
        }
    }
}

fn require_enabled(consumer: &Consumer) -> Result<(), IngestError> {
    if consumer.enabled { Ok(()) } else { Err(consumers::disabled()) }
}

async fn who_am_i(State(state): State<AppState>, AuthedConsumer(consumer): AuthedConsumer) -> ApiResult<Json<Value>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(Value::Object(consumers::info(&mut db, &consumer).await?)))
}

#[derive(serde::Deserialize)]
struct EventsQuery {
    limit: Option<String>,
}

async fn events(
    State(state): State<AppState>,
    AuthedConsumer(consumer): AuthedConsumer,
    QueryParams(query): QueryParams<EventsQuery>,
) -> ApiResult<Json<Value>> {
    let mut errors = ValidationErrors::default();
    let limit = query_int(&mut errors, "limit", query.limit.as_deref());
    if let Some(n) = limit
        && !(1..=consumers::MAX_LIMIT).contains(&n) {
        return Err(IngestError::new(
            422,
            "invalid_query",
            format!("limit must be between 1 and {}.", consumers::MAX_LIMIT),
        )
        .into());
    }
    if !errors.is_empty() {
        return Err(IngestError::new(422, "invalid_query", "limit must be a whole number.").into());
    }
    require_enabled(&consumer)?;
    let mut tx = state.pool.begin().await?;
    let events = consumers::lease(&mut tx, &consumer.name, limit.unwrap_or(consumers::DEFAULT_LIMIT)).await?;
    tx.commit().await?;
    Ok(Json(json!({"events": events, "lease_seconds": consumers::LEASE_SECONDS})))
}

async fn acks(
    State(state): State<AppState>,
    AuthedConsumer(consumer): AuthedConsumer,
    body: Bytes,
) -> ApiResult<Json<AckResult>> {
    if body.len() > consumers::MAX_ACK_BYTES {
        return Err(IngestError::new(
            413,
            "body_too_large",
            format!("The body must be at most {} KB.", consumers::MAX_ACK_BYTES / 1024),
        )
        .into());
    }
    let payload: Value = serde_json::from_slice(&body).map_err(|_| {
        IngestError::new(422, "invalid_ack", "The body is not JSON.").with("errors", json!([]))
    })?;
    let ack = consumers::parse_ack(&payload)?;
    require_enabled(&consumer)?;
    let mut tx = state.pool.begin().await?;
    let result = consumers::acknowledge(&mut tx, &consumer.name, &ack).await?;
    tx.commit().await?;
    Ok(Json(result))
}

fn report_body(body: &Bytes, limit: usize, invalid: &str) -> Result<Value, IngestError> {
    if body.len() > limit {
        return Err(IngestError::new(413, "body_too_large", format!("The body must be at most {} KB.", limit / 1024)));
    }
    serde_json::from_slice(body).map_err(|_| IngestError::new(422, invalid, "The body is not JSON.").with("errors", json!([])))
}

/// The consumer reports one thing about its own health (extension-status contract).
async fn post_status(
    State(state): State<AppState>,
    AuthedConsumer(consumer): AuthedConsumer,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    // As a source's: stored while the consumer is paused, too.
    let payload = report_body(&body, MAX_STATUS_BYTES, "invalid_status")?;
    let mut db = state.pool.acquire().await?;
    match ops::record_status(&mut db, Reporter::Consumer(&consumer.name), &payload).await {
        Ok((key, state)) => Ok(Json(json!({"key": key, "state": state}))),
        Err(StatusError::Invalid(message)) => {
            Err(IngestError::new(422, "invalid_status", message).with("errors", json!([])).into())
        }
        Err(StatusError::Db(e)) => Err(e.into()),
    }
}

/// The consumer sends its warnings and errors for Settings → Logs (log reports).
async fn post_logs(
    State(state): State<AppState>,
    AuthedConsumer(consumer): AuthedConsumer,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let payload = report_body(&body, logs::MAX_INGEST_BYTES, "invalid_logs")?;
    let mut tx = state.pool.begin().await?;
    let result = logs::record_ingested(&mut tx, Reporter::Consumer(&consumer.name), &consumer.name, &payload).await;
    match result {
        Ok((stored, dropped)) => {
            tx.commit().await?;
            Ok(Json(json!({"stored": stored, "dropped": dropped})))
        }
        Err(logs::LogsError::Invalid(message)) => {
            Err(IngestError::new(422, "invalid_logs", message).with("errors", json!([])).into())
        }
        Err(logs::LogsError::Db(e)) => Err(e.into()),
    }
}
