//! Manager API for completion consumers (contract 2.0): register a consumer
//! with the events it wants, rotate its token, pause or delete it. Like release
//! sources, everyone on staff can see them and only admins change them.

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::consumers::{self, known_event_type, new_token, valid_name};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{Body, FullPath, PathParams};
use crate::web::session::{Admin, Manager, lock_live_session};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/consumers", get(list_consumers).post(create_consumer))
        .route("/consumers/{name}", patch(update_consumer).delete(delete_consumer))
        .route("/consumers/{name}/rotate-token", post(rotate_token))
}

#[derive(sqlx::FromRow)]
struct ConsumerRow {
    name: String,
    label: String,
    enabled: bool,
    has_token: bool,
    first_seen_at: Option<Ts>,
    last_poll_at: Option<Ts>,
    last_success_at: Option<Ts>,
    last_error_at: Option<Ts>,
    last_error: Option<String>,
}

const COLUMNS: &str = "name, coalesce(label, name) AS label, enabled, token_hash IS NOT NULL AS has_token, \
                       first_seen_at, last_poll_at, last_success_at, last_error_at, last_error";

#[derive(Serialize)]
struct ConsumerOut {
    name: String,
    label: String,
    /// Set by a manager; a disabled consumer is refused and its events wait.
    enabled: bool,
    /// False for a consumer carried over from an in-process install until a
    /// manager rotates its token.
    has_token: bool,
    events: Vec<String>,
    first_seen_at: Option<Ts>,
    last_poll_at: Option<Ts>,
    last_success_at: Option<Ts>,
    last_error_at: Option<Ts>,
    /// The consumer's own words about its last failed delivery.
    last_error: Option<String>,
    pending: i64,
    failed: i64,
    delivered: i64,
}

/// Shown once; only its hash is stored.
#[derive(Serialize)]
struct ConsumerCreated {
    #[serde(flatten)]
    consumer: ConsumerOut,
    token: String,
}

async fn out(db: &mut PgConnection, c: ConsumerRow) -> sqlx::Result<ConsumerOut> {
    let counts: Vec<(String, i64)> =
        sqlx::query_as("SELECT status, count(*) FROM outbox_delivery WHERE consumer = $1 GROUP BY status")
            .bind(&c.name)
            .fetch_all(&mut *db)
            .await?;
    let count = |status: &str| counts.iter().find(|(s, _)| s == status).map_or(0, |(_, n)| *n);
    Ok(ConsumerOut {
        events: consumers::events_of(db, &c.name).await?,
        pending: count("pending"),
        failed: count("failed"),
        delivered: count("delivered"),
        last_error: c.last_error.filter(|e| !e.is_empty()),
        name: c.name,
        label: c.label,
        enabled: c.enabled,
        has_token: c.has_token,
        first_seen_at: c.first_seen_at,
        last_poll_at: c.last_poll_at,
        last_success_at: c.last_success_at,
        last_error_at: c.last_error_at,
    })
}

async fn get_consumer(db: &mut PgConnection, name: &str) -> ApiResult<ConsumerRow> {
    sqlx::query_as(&format!("SELECT {COLUMNS} FROM consumer WHERE name = $1 FOR UPDATE"))
        .bind(name)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such consumer."))
}

fn check_label(errors: &mut ValidationErrors, label: &str) {
    let n = label.trim().chars().count();
    if n < 1 {
        errors.push(&["body", "label"], "string_too_short", "String should have at least 1 character");
    } else if n > 80 {
        errors.push(&["body", "label"], "string_too_long", "String should have at most 80 characters");
    }
}

fn check_events(errors: &mut ValidationErrors, events: &[String]) {
    if events.is_empty() {
        errors.push(&["body", "events"], "too_short", "Choose at least one event type.");
    }
    for (i, event) in events.iter().enumerate() {
        let index = i.to_string();
        if !known_event_type(event) {
            errors.push(&["body", "events", &index], "value_error", format!("Unknown event type {event:?}."));
        } else if events[..i].contains(event) {
            errors.push(&["body", "events", &index], "value_error", format!("{event} is listed twice."));
        }
    }
}

async fn list_consumers(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<ConsumerOut>>> {
    let mut db = state.pool.acquire().await?;
    let rows: Vec<ConsumerRow> = sqlx::query_as(&format!("SELECT {COLUMNS} FROM consumer ORDER BY name"))
        .fetch_all(&mut *db)
        .await?;
    let mut out_rows = Vec::with_capacity(rows.len());
    for row in rows {
        out_rows.push(out(&mut db, row).await?);
    }
    Ok(Json(out_rows))
}

#[derive(Deserialize)]
struct ConsumerCreate {
    name: String,
    label: String,
    events: Vec<String>,
}

async fn create_consumer(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    Body(body): Body<ConsumerCreate>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    if !valid_name(&body.name) {
        errors.push(
            &["body", "name"],
            "string_pattern_mismatch",
            "String should match pattern '^[a-z0-9][a-z0-9-]{0,31}$'",
        );
    }
    check_label(&mut errors, &body.label);
    check_events(&mut errors, &body.events);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let (token, token_hash) = new_token();
    let row: Option<ConsumerRow> = sqlx::query_as(&format!(
        "INSERT INTO consumer (name, label, token_hash, created_by_id) VALUES ($1, $2, $3, $4) \
         ON CONFLICT (name) DO NOTHING RETURNING {COLUMNS}"
    ))
    .bind(&body.name)
    .bind(body.label.trim())
    .bind(token_hash)
    .bind(authed.user.id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some(row) = row else {
        return Err(ApiError::conflict("A consumer with that name exists."));
    };
    consumers::set_events(&mut tx, &row.name, &body.events).await?;
    let mut details = Map::new();
    details.insert("events".into(), json!(body.events));
    activity::record(&mut tx, Some(&authed.user), "consumer.created", Target::new("consumer", None, &row.name), details)
        .await?;
    let consumer = out(&mut tx, row).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(ConsumerCreated { consumer, token })).into_response())
}

#[derive(Deserialize)]
struct ConsumerPatch {
    #[serde(default)]
    label: Option<String>,
    #[serde(default)]
    events: Option<Vec<String>>,
    #[serde(default)]
    enabled: Option<bool>,
}

async fn update_consumer(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(name): PathParams<String>,
    Body(body): Body<ConsumerPatch>,
) -> ApiResult<Json<ConsumerOut>> {
    let mut errors = ValidationErrors::default();
    if let Some(label) = &body.label {
        check_label(&mut errors, label);
    }
    if let Some(events) = &body.events {
        check_events(&mut errors, events);
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let mut row = get_consumer(&mut tx, &name).await?;
    let events_before = consumers::events_of(&mut tx, &row.name).await?;
    let fields = |c: &ConsumerRow, events: &[String]| -> Map<String, Value> {
        let mut m = Map::new();
        m.insert("label".into(), json!(c.label));
        m.insert("enabled".into(), json!(c.enabled));
        m.insert("events".into(), json!(events));
        m
    };
    let before = fields(&row, &events_before);
    if let Some(label) = body.label {
        row.label = label.trim().to_owned();
    }
    if let Some(enabled) = body.enabled {
        row.enabled = enabled;
    }
    sqlx::query("UPDATE consumer SET label = $2, enabled = $3 WHERE name = $1")
        .bind(&row.name)
        .bind(&row.label)
        .bind(row.enabled)
        .execute(&mut *tx)
        .await?;
    if let Some(events) = &body.events {
        consumers::set_events(&mut tx, &row.name, events).await?;
    }
    let events_after = consumers::events_of(&mut tx, &row.name).await?;
    let diff = activity::changes(&before, &fields(&row, &events_after), &[]);
    if !diff.is_empty() {
        let mut details = Map::new();
        details.insert("changes".into(), Value::Object(diff));
        activity::record(&mut tx, Some(&authed.user), "consumer.edited", Target::new("consumer", None, &row.name), details)
            .await?;
    }
    let consumer = out(&mut tx, row).await?;
    tx.commit().await?;
    Ok(Json(consumer))
}

async fn rotate_token(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(name): PathParams<String>,
) -> ApiResult<Json<ConsumerCreated>> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let mut row = get_consumer(&mut tx, &name).await?;
    let (token, token_hash) = new_token();
    sqlx::query("UPDATE consumer SET token_hash = $2 WHERE name = $1")
        .bind(&row.name)
        .bind(token_hash)
        .execute(&mut *tx)
        .await?;
    row.has_token = true;
    activity::record_plain(&mut tx, Some(&authed.user), "consumer.token_rotated", Target::new("consumer", None, &row.name))
        .await?;
    let consumer = out(&mut tx, row).await?;
    tx.commit().await?;
    Ok(Json(ConsumerCreated { consumer, token }))
}

/// Removes the consumer with its event types and deliveries. Events stay.
async fn delete_consumer(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(name): PathParams<String>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let row = get_consumer(&mut tx, &name).await?;
    sqlx::query("DELETE FROM consumer WHERE name = $1").bind(&row.name).execute(&mut *tx).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "consumer.deleted", Target::new("consumer", None, &row.name))
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
