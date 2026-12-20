//! Manager API for release sources: register an adapter, rotate its token, set
//! its mode (the Python core's `enc0re.web.routes.sources`).

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::auth::{sha256_hex, token_urlsafe};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::time::Ts;
use crate::web::extract::{Body, FullPath, PathParams};
use crate::web::session::{Admin, Manager, lock_live_session};
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/sources", get(list_sources).post(create_source))
        .route("/sources/{source_id}", patch(update_source))
        .route("/sources/{source_id}/rotate-token", post(rotate_token))
}

const MODES: &[&str] = &["trusted", "review", "observe"];
const MODE_ERROR: &str = "Input should be 'trusted', 'review' or 'observe'";

#[derive(sqlx::FromRow)]
struct SourceRow {
    id: i64,
    name: String,
    label: String,
    mode: String,
    enabled: bool,
    created_at: Ts,
    last_batch_at: Option<Ts>,
    last_batch_size: Option<i32>,
    checkpoint: Option<String>,
}

const COLUMNS: &str = "id, name, label, mode, enabled, created_at, last_batch_at, last_batch_size, checkpoint";

#[derive(Serialize)]
struct SourceOut {
    id: i64,
    name: String,
    label: String,
    mode: String,
    /// mode == "trusted", kept for clients written before modes.
    trusted: bool,
    enabled: bool,
    created_at: Ts,
    last_batch_at: Option<Ts>,
    last_batch_size: Option<i32>,
    checkpoint: Option<String>,
    sightings: i64,
    pending: i64,
    unresolved: i64,
    ignored: i64,
}

/// Shown once; only its hash is stored.
#[derive(Serialize)]
struct SourceCreated {
    #[serde(flatten)]
    source: SourceOut,
    token: String,
}

/// A fresh source token and its hash (`enc0re.ingest.new_token`).
fn new_token() -> (String, String) {
    let token = format!("cs_{}", token_urlsafe(32));
    let hash = sha256_hex(&token);
    (token, hash)
}

async fn out(db: &mut PgConnection, s: SourceRow) -> sqlx::Result<SourceOut> {
    let counts: Vec<(String, i64)> =
        sqlx::query_as("SELECT match_status, count(*) FROM sighting WHERE source_id = $1 GROUP BY match_status")
            .bind(s.id)
            .fetch_all(db)
            .await?;
    let count = |status: &str| counts.iter().find(|(k, _)| k == status).map_or(0, |(_, n)| *n);
    Ok(SourceOut {
        trusted: s.mode == "trusted",
        sightings: counts.iter().map(|(_, n)| n).sum(),
        pending: count("pending"),
        unresolved: count("unresolved"),
        ignored: count("ignored"),
        id: s.id,
        name: s.name,
        label: s.label,
        mode: s.mode,
        enabled: s.enabled,
        created_at: s.created_at,
        last_batch_at: s.last_batch_at,
        last_batch_size: s.last_batch_size,
        checkpoint: s.checkpoint,
    })
}

async fn get_source(db: &mut PgConnection, source_id: i64) -> ApiResult<SourceRow> {
    sqlx::query_as(&format!("SELECT {COLUMNS} FROM release_source WHERE id = $1 FOR UPDATE"))
        .bind(source_id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such source."))
}

fn check_label(errors: &mut ValidationErrors, label: &str) {
    let n = label.chars().count();
    if n < 1 {
        errors.push(&["body", "label"], "string_too_short", "String should have at least 1 character");
    } else if n > 80 {
        errors.push(&["body", "label"], "string_too_long", "String should have at most 80 characters");
    }
}

fn check_mode(errors: &mut ValidationErrors, mode: &str) {
    if !MODES.contains(&mode) {
        errors.push(&["body", "mode"], "literal_error", MODE_ERROR);
    }
}

/// `^[a-z0-9][a-z0-9-]{0,31}$`
fn valid_name(name: &str) -> bool {
    let mut chars = name.chars();
    let lower = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit();
    chars.next().is_some_and(lower) && name.len() <= 32 && chars.all(|c| lower(c) || c == '-')
}

async fn list_sources(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<SourceOut>>> {
    let mut db = state.pool.acquire().await?;
    let rows: Vec<SourceRow> = sqlx::query_as(&format!("SELECT {COLUMNS} FROM release_source ORDER BY name"))
        .fetch_all(&mut *db)
        .await?;
    let mut out_rows = Vec::with_capacity(rows.len());
    for row in rows {
        out_rows.push(out(&mut db, row).await?);
    }
    Ok(Json(out_rows))
}

#[derive(Deserialize)]
struct SourceCreate {
    name: String,
    label: String,
    #[serde(default = "review")]
    mode: String,
}

fn review() -> String {
    "review".to_owned()
}

async fn create_source(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    Body(body): Body<SourceCreate>,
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
    check_mode(&mut errors, &body.mode);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let (token, token_hash) = new_token();
    let row: Option<SourceRow> = sqlx::query_as(&format!(
        "INSERT INTO release_source (name, label, mode, token_hash, created_by_id) VALUES ($1, $2, $3, $4, $5) \
         ON CONFLICT (name) DO NOTHING RETURNING {COLUMNS}"
    ))
    .bind(&body.name)
    .bind(body.label.trim())
    .bind(&body.mode)
    .bind(token_hash)
    .bind(authed.user.id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some(row) = row else {
        return Err(ApiError::conflict("A source with that name exists."));
    };
    let mut details = Map::new();
    details.insert("mode".into(), json!(row.mode));
    activity::record(&mut tx, Some(&authed.user), "source.created", Target::new("source", Some(row.id), &row.name), details)
        .await?;
    let source = out(&mut tx, row).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(SourceCreated { source, token })).into_response())
}

#[derive(Deserialize)]
struct SourcePatch {
    #[serde(default)]
    label: Option<String>,
    #[serde(default)]
    mode: Option<String>,
    #[serde(default)]
    enabled: Option<bool>,
}

async fn update_source(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(source_id): PathParams<i64>,
    Body(body): Body<SourcePatch>,
) -> ApiResult<Json<SourceOut>> {
    let mut errors = ValidationErrors::default();
    if let Some(label) = &body.label {
        check_label(&mut errors, label);
    }
    if let Some(mode) = &body.mode {
        check_mode(&mut errors, mode);
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let mut source = get_source(&mut tx, source_id).await?;
    let fields = |s: &SourceRow| -> Map<String, Value> {
        let mut m = Map::new();
        m.insert("label".into(), json!(s.label));
        m.insert("mode".into(), json!(s.mode));
        m.insert("enabled".into(), json!(s.enabled));
        m
    };
    let before = fields(&source);
    let was = source.mode.clone();
    if let Some(label) = body.label {
        source.label = label.trim().to_owned();
    }
    if let Some(mode) = body.mode {
        source.mode = mode;
    }
    if let Some(enabled) = body.enabled {
        source.enabled = enabled;
    }
    sqlx::query("UPDATE release_source SET label = $2, mode = $3, enabled = $4 WHERE id = $1")
        .bind(source.id)
        .bind(&source.label)
        .bind(&source.mode)
        .bind(source.enabled)
        .execute(&mut *tx)
        .await?;
    if was == "review" && source.mode != "review" {
        // Its sightings waiting for confirmation no longer need it: they are
        // matched again under the new mode. Other sightings keep their outcome.
        sqlx::query(
            "UPDATE sighting SET match_status = 'pending', match_reason = NULL, match_detail = NULL, \
             attempts = 0, next_attempt_at = NULL \
             WHERE source_id = $1 AND match_status = 'unresolved' AND match_reason = 'untrusted_source'",
        )
        .bind(source.id)
        .execute(&mut *tx)
        .await?;
    }
    let diff = activity::changes(&before, &fields(&source), &[]);
    if !diff.is_empty() {
        let mut details = Map::new();
        details.insert("changes".into(), Value::Object(diff));
        activity::record(&mut tx, Some(&authed.user), "source.edited", Target::new("source", Some(source.id), &source.name), details)
            .await?;
    }
    let source = out(&mut tx, source).await?;
    tx.commit().await?;
    Ok(Json(source))
}

async fn rotate_token(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(source_id): PathParams<i64>,
) -> ApiResult<Json<SourceCreated>> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let row = get_source(&mut tx, source_id).await?;
    let (token, token_hash) = new_token();
    sqlx::query("UPDATE release_source SET token_hash = $2 WHERE id = $1")
        .bind(row.id)
        .bind(token_hash)
        .execute(&mut *tx)
        .await?;
    activity::record_plain(&mut tx, Some(&authed.user), "source.token_rotated", Target::new("source", Some(row.id), &row.name))
        .await?;
    let source = out(&mut tx, row).await?;
    tx.commit().await?;
    Ok(Json(SourceCreated { source, token }))
}

#[cfg(test)]
mod tests {
    use super::valid_name;

    #[test]
    fn source_names() {
        for ok in ["a", "0", "my-source", &"a".repeat(32)] {
            assert!(valid_name(ok), "{ok}");
        }
        for bad in ["", "-a", "A", "a_b", &"a".repeat(33), "é"] {
            assert!(!valid_name(bad), "{bad}");
        }
    }
}
