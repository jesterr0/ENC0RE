//! The release source HTTP API (the Python core's `enc0re.web.routes.ingest`,
//! docs/reference/contracts/release-source.md).
//!
//! Authenticated by a per-source bearer token, never by a cookie, so these
//! routes sit outside the CSRF-protected cookie API.

use axum::body::Bytes;
use axum::extract::{FromRequestParts, State};
use axum::http::StatusCode;
use axum::http::header::AUTHORIZATION;
use axum::http::request::Parts;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::contract::{IngestError, SUPPORTED_CONTRACTS};
use crate::ingest::store::{
    self, Failure, IngestResult, Items, ItemsPage, MAX_BODY_BYTES, MAX_ITEMS_PAGE, RequestResult, Source,
    WithdrawalResult, bad_token,
};
use crate::logs;
use crate::ops::{self, StatusError};
use crate::web::AppState;
use crate::web::extract::{QueryParams, query_int};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/api/ingest/v1/source", get(who_am_i))
        .route("/api/ingest/v1/sightings", post(post_sightings))
        .route("/api/ingest/v1/withdrawals", post(post_withdrawals))
        .route("/api/ingest/v1/items", get(get_items))
        .route("/api/ingest/v1/requests", post(post_requests))
        .route("/api/ingest/v1/request-withdrawals", post(post_request_withdrawals))
        .route("/api/ingest/v1/request-items", get(get_request_items))
        .route("/api/ingest/v1/status", post(post_status))
        .route("/api/ingest/v1/logs", post(post_logs))
}

impl From<IngestError> for ApiError {
    fn from(e: IngestError) -> Self {
        let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::UNPROCESSABLE_ENTITY);
        ApiError { status, detail: e.detail, headers: Vec::new() }
    }
}

impl From<Failure> for ApiError {
    fn from(f: Failure) -> Self {
        match f {
            Failure::Refused(e) => e.into(),
            Failure::Db(e) => e.into(),
        }
    }
}

/// The source whose bearer token came with the request.
pub struct AuthedSource(pub Source);

impl FromRequestParts<AppState> for AuthedSource {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let header = parts.headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).unwrap_or("");
        let (scheme, token) = header.split_once(' ').unwrap_or((header, ""));
        if !scheme.eq_ignore_ascii_case("bearer") {
            return Err(bad_token().into());
        }
        let mut db = state.pool.acquire().await?;
        match store::find_source(&mut db, token.trim()).await? {
            Some(source) => Ok(AuthedSource(source)),
            None => Err(bad_token().into()),
        }
    }
}

/// The body as JSON, refused past `limit` bytes.
fn json_body(body: &Bytes, limit: usize) -> Result<Value, IngestError> {
    if body.len() > limit {
        return Err(IngestError::new(413, "batch_too_large", format!("The body must be at most {} KB.", limit / 1024)));
    }
    serde_json::from_slice(body)
        .map_err(|_| IngestError::new(422, "invalid_batch", "The body is not JSON.").with("errors", json!([])))
}

#[derive(Serialize)]
struct SourceInfo {
    name: String,
    label: String,
    /// trusted, review or observe. `trusted` is mode == "trusted".
    mode: String,
    trusted: bool,
    enabled: bool,
    checkpoint: Option<String>,
    contracts: Vec<&'static str>,
}

async fn who_am_i(AuthedSource(source): AuthedSource) -> Json<SourceInfo> {
    Json(SourceInfo {
        trusted: source.mode == "trusted",
        name: source.name,
        label: source.label,
        mode: source.mode,
        enabled: source.enabled,
        checkpoint: source.checkpoint,
        contracts: SUPPORTED_CONTRACTS.to_vec(),
    })
}

/// Run one write under the source's lock and commit it.
async fn write<T, F>(state: &AppState, source: &Source, body: &Bytes, limit: usize, run: F) -> ApiResult<Json<T>>
where
    F: AsyncFnOnce(&mut PgConnection, &Source, &Value) -> Result<T, Failure>,
{
    let payload = json_body(body, limit)?;
    let mut tx = state.pool.begin().await?;
    let current = store::lock_for_write(&mut tx, source).await?;
    let result = run(&mut tx, &current, &payload).await?;
    tx.commit().await?;
    Ok(Json(result))
}

async fn post_sightings(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<IngestResult>> {
    write(&state, &source, &body, MAX_BODY_BYTES, async |db, s, p| store::submit(db, s, p).await).await
}

/// Contract 1.3: the source's tracker no longer has these items.
async fn post_withdrawals(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<WithdrawalResult>> {
    write(&state, &source, &body, MAX_BODY_BYTES, async |db, s, p| {
        store::withdraw(db, s, p, Items::Sightings).await
    })
    .await
}

async fn post_requests(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<RequestResult>> {
    write(&state, &source, &body, MAX_BODY_BYTES, async |db, s, p| store::submit_requests(db, s, p).await).await
}

/// Contract 1.4: requests the tracker deleted or no longer aims at the group.
async fn post_request_withdrawals(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<WithdrawalResult>> {
    write(&state, &source, &body, MAX_BODY_BYTES, async |db, s, p| {
        store::withdraw(db, s, p, Items::Requests).await
    })
    .await
}

#[derive(Deserialize)]
struct PageQuery {
    cursor: Option<String>,
    limit: Option<String>,
}

async fn items_page(state: &AppState, source: &Source, q: PageQuery, items: Items) -> ApiResult<Json<ItemsPage>> {
    let mut errors = ValidationErrors::default();
    let limit = query_int(&mut errors, "limit", q.limit.as_deref());
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let page = store::live_items(&mut db, source, q.cursor.as_deref(), limit.unwrap_or(MAX_ITEMS_PAGE), items).await?;
    Ok(Json(page))
}

/// Contract 1.3: the source's live item IDs, a page at a time, for diffing.
async fn get_items(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    QueryParams(q): QueryParams<PageQuery>,
) -> ApiResult<Json<ItemsPage>> {
    items_page(&state, &source, q, Items::Sightings).await
}

async fn get_request_items(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    QueryParams(q): QueryParams<PageQuery>,
) -> ApiResult<Json<ItemsPage>> {
    items_page(&state, &source, q, Items::Requests).await
}

#[derive(Serialize)]
struct StatusAck {
    key: String,
    state: String,
}

/// An extension reports one thing about its own health (extension-status contract).
async fn post_status(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<StatusAck>> {
    write(&state, &source, &body, MAX_BODY_BYTES, async |db, s, p| {
        match ops::record_status(db, ops::Reporter::Source(s.id), p).await {
            Ok((key, state)) => Ok(StatusAck { key, state }),
            Err(StatusError::Invalid(message)) => {
                Err(IngestError::new(422, "invalid_status", message).with("errors", json!([])).into())
            }
            Err(StatusError::Db(e)) => Err(e.into()),
        }
    })
    .await
}

#[derive(Serialize)]
struct LogsAck {
    stored: usize,
    dropped: usize,
}

/// An extension sends its warnings and errors for Settings → Logs (log reports).
async fn post_logs(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<LogsAck>> {
    write(&state, &source, &body, logs::MAX_INGEST_BYTES, async |db, s, p| {
        match logs::record_ingested(db, ops::Reporter::Source(s.id), &s.name, p).await {
            Ok((stored, dropped)) => Ok(LogsAck { stored, dropped }),
            Err(logs::LogsError::Invalid(message)) => {
                Err(IngestError::new(422, "invalid_logs", message).with("errors", json!([])).into())
            }
            Err(logs::LogsError::Db(e)) => Err(e.into()),
        }
    })
    .await
}
