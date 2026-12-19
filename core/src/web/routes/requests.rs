//! Tracker requests: the members' list, and the managers' review (the Python
//! core's `enc0re.web.routes.requests`, docs/scope/request-sources.md).
//!
//! Requests arrive through the release source API; here members read them and
//! managers answer the ones the worker couldn't match. Nothing here touches claims.

use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::settings;
use crate::tracker_requests::{RequestFilter, RequestRow, list_requests, request_sources};
use crate::variants::current_profile;
use crate::web::extract::{Body, PathParams, check_range, query_int};
use crate::web::session::{Admin, CurrentUser, Manager};
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/requests", get(list_all))
        .route("/requests/settings", get(get_settings).patch(patch_settings))
        .route("/requests/review", get(review))
        .route("/requests/{request_id}/title", post(set_title))
        .route("/requests/{request_id}/dismiss", post(dismiss))
}

#[derive(Serialize)]
struct SourceRef {
    name: String,
    label: String,
}

#[derive(Serialize)]
struct RequestPage {
    total: i64,
    page: i64,
    page_size: i64,
    items: Vec<RequestRow>,
    /// Sources with requests, for the filter.
    sources: Vec<SourceRef>,
}

async fn page_out(db: &mut PgConnection, f: &RequestFilter, page: i64, page_size: i64) -> sqlx::Result<RequestPage> {
    let profile = current_profile(db).await?;
    let (total, items) = list_requests(db, f, page, page_size, &profile).await?;
    let sources = request_sources(db).await?.into_iter().map(|(name, label)| SourceRef { name, label }).collect();
    Ok(RequestPage { total, page, page_size, items, sources })
}

type Pairs = Vec<(String, String)>;

fn query_pairs(raw: Option<String>) -> Pairs {
    url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect()
}

fn one(pairs: &Pairs, name: &str) -> Option<String> {
    pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone())
}

/// `page` and `page_size` as FastAPI checks them.
fn paging(errors: &mut ValidationErrors, pairs: &Pairs) -> (i64, i64) {
    let page = query_int(errors, "page", one(pairs, "page").as_deref());
    check_range(errors, "page", page, 1, 100_000);
    let page_size = query_int(errors, "page_size", one(pairs, "page_size").as_deref());
    check_range(errors, "page_size", page_size, 1, 100);
    (page.unwrap_or(1), page_size.unwrap_or(50))
}

/// Open requests first (highest reward, then oldest), then pending, then
/// filled. Requests with no title yet are listed too, still linking to the tracker.
async fn list_all(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<RequestPage>> {
    let pairs = query_pairs(raw);
    let mut errors = ValidationErrors::default();
    let state_filter = one(&pairs, "state");
    if state_filter.as_deref().is_some_and(|s| !["open", "pending", "filled"].contains(&s)) {
        errors.push(&["query", "state"], "literal_error", "Input should be 'open', 'pending' or 'filled'");
    }
    let source = one(&pairs, "source");
    if source.as_deref().is_some_and(|s| s.chars().count() > 32) {
        errors.push(&["query", "source"], "string_too_long", "String should have at most 32 characters");
    }
    let media_type = one(&pairs, "media_type");
    if media_type.as_deref().is_some_and(|m| m != "movie" && m != "tv") {
        errors.push(&["query", "media_type"], "literal_error", "Input should be 'movie' or 'tv'");
    }
    let (page, page_size) = paging(&mut errors, &pairs);
    errors.finish()?;
    let f = RequestFilter { state: state_filter, source, media_type, ..Default::default() };
    let mut db = state.pool.acquire().await?;
    Ok(Json(page_out(&mut db, &f, page, page_size).await?))
}

// ---------------------------------------------------------------- settings

#[derive(Serialize)]
struct SettingsOut {
    /// The strip of the top open requests above Browse.
    strip: bool,
}

#[derive(Deserialize)]
struct SettingsPatch {
    #[serde(default)]
    strip: Option<bool>,
}

async fn get_settings(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<SettingsOut>> {
    Ok(Json(SettingsOut { strip: settings::get_bool(&state.pool, "requests.strip").await? }))
}

async fn patch_settings(
    State(state): State<AppState>,
    Admin(authed): Admin,
    Body(body): Body<SettingsPatch>,
) -> ApiResult<Json<SettingsOut>> {
    let mut tx = state.pool.begin().await?;
    let key = "requests.strip";
    let before = settings::get(&mut *tx, key).await?;
    if let Some(strip) = body.strip {
        settings::set(&mut *tx, key, &json!(strip), Some(authed.user.id)).await?;
    }
    let after = settings::get(&mut *tx, key).await?;
    let diff = activity::changes(
        &Map::from_iter([(key.to_owned(), before)]),
        &Map::from_iter([(key.to_owned(), after.clone())]),
        &[],
    );
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "settings.requests", Target::site(), details).await?;
    }
    tx.commit().await?;
    Ok(Json(SettingsOut { strip: settings::truthy(&after) }))
}

// ---------------------------------------------------------------- review

/// Requests the worker couldn't match, with the reason.
async fn review(
    State(state): State<AppState>,
    Manager(_): Manager,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<RequestPage>> {
    let pairs = query_pairs(raw);
    let mut errors = ValidationErrors::default();
    let (page, page_size) = paging(&mut errors, &pairs);
    errors.finish()?;
    let f = RequestFilter { unresolved: true, ..Default::default() };
    let mut db = state.pool.acquire().await?;
    Ok(Json(page_out(&mut db, &f, page, page_size).await?))
}

#[derive(sqlx::FromRow)]
struct Locked {
    id: i64,
    name: String,
    match_status: String,
}

async fn locked(db: &mut PgConnection, request_id: i64) -> ApiResult<Locked> {
    sqlx::query_as(
        "SELECT id, name, match_status FROM tracker_request WHERE id = $1 AND withdrawn_at IS NULL FOR UPDATE",
    )
    .bind(request_id)
    .fetch_optional(db)
    .await?
    .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such request."))
}

async fn one_request(db: &mut PgConnection, request_id: i64) -> sqlx::Result<RequestRow> {
    let profile = current_profile(db).await?;
    let f = RequestFilter { id: Some(request_id), ..Default::default() };
    let (_, mut rows) = list_requests(db, &f, 1, 1, &profile).await?;
    Ok(rows.remove(0))
}

#[derive(Deserialize)]
struct TitleIn {
    media_type: String,
    tmdb_id: i64,
    /// Series: the season the request is for. A name that says it needs none.
    #[serde(default)]
    season_number: Option<i64>,
}

/// Tell the matcher which title (and season) a request is for; it matches it
/// again. The answer stays with the request when the tracker changes it.
async fn set_title(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(request_id): PathParams<i64>,
    Body(body): Body<TitleIn>,
) -> ApiResult<Json<RequestRow>> {
    let mut errors = ValidationErrors::default();
    if body.media_type != "movie" && body.media_type != "tv" {
        errors.push(&["body", "media_type"], "literal_error", "Input should be 'movie' or 'tv'");
    }
    if body.tmdb_id < 1 {
        errors.push(&["body", "tmdb_id"], "greater_than_equal", "Input should be greater than or equal to 1");
    }
    match body.season_number {
        Some(n) if n < 0 => {
            errors.push(&["body", "season_number"], "greater_than_equal", "Input should be greater than or equal to 0")
        }
        Some(n) if n > 9999 => {
            errors.push(&["body", "season_number"], "less_than_equal", "Input should be less than or equal to 9999")
        }
        _ => {}
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let q = locked(&mut tx, request_id).await?;
    if body.media_type == "movie" && body.season_number.is_some() {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, "A movie has no season."));
    }
    let title: Option<String> =
        sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
            .bind(&body.media_type)
            .bind(body.tmdb_id)
            .fetch_optional(&mut *tx)
            .await?;
    let Some(title) = title else {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, "That title is not in the catalog."));
    };
    let title_set = json!({
        "media_type": body.media_type, "tmdb_id": body.tmdb_id, "season_number": body.season_number,
    });
    sqlx::query(
        "UPDATE tracker_request SET title_set = $2, title_set_by = $3, dismissed_at = NULL, dismissed_by = NULL, \
         match_status = 'pending', match_reason = NULL, match_detail = NULL, last_error = NULL, \
         attempts = 0, next_attempt_at = NULL WHERE id = $1",
    )
    .bind(q.id)
    .bind(title_set)
    .bind(authed.user.id)
    .execute(&mut *tx)
    .await?;
    let season = body.season_number.map(|n| n as i32);
    let label = activity::work_label(Some(&title), &body.media_type, body.tmdb_id, season);
    let details = Map::from_iter([("title".to_owned(), json!(label))]);
    activity::record(&mut tx, Some(&authed.user), "request.title_set", Target::new("request", Some(q.id), &q.name), details)
        .await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_request(&mut db, request_id).await?))
}

#[derive(Deserialize)]
struct DismissIn {
    #[serde(default)]
    reason: Option<String>,
}

/// Hide a request nobody can act on. It stays hidden until the tracker changes it.
async fn dismiss(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(request_id): PathParams<i64>,
    Body(body): Body<DismissIn>,
) -> ApiResult<Json<RequestRow>> {
    if body.reason.as_deref().is_some_and(|r| r.chars().count() > 500) {
        return Err(ValidationErrors::default()
            .field(&["body", "reason"], "string_too_long", "String should have at most 500 characters")
            .into_error());
    }
    let mut tx = state.pool.begin().await?;
    let q = locked(&mut tx, request_id).await?;
    if q.match_status != "unresolved" && q.match_status != "pending" {
        return Err(ApiError::conflict("Only a request waiting for review can be dismissed."));
    }
    let note = body.reason.as_deref().unwrap_or("").trim().to_owned();
    let detail = if note.is_empty() {
        format!("Dismissed by {}.", authed.user.username)
    } else {
        format!("Dismissed by {}: {note}", authed.user.username)
    };
    sqlx::query(
        "UPDATE tracker_request SET match_status = 'dismissed', dismissed_at = now(), dismissed_by = $2, \
         match_detail = $3 WHERE id = $1",
    )
    .bind(q.id)
    .bind(authed.user.id)
    .bind(detail)
    .execute(&mut *tx)
    .await?;
    let details = Map::from_iter([("reason".to_owned(), if note.is_empty() { Value::Null } else { json!(note) })]);
    activity::record(&mut tx, Some(&authed.user), "request.dismissed", Target::new("request", Some(q.id), &q.name), details)
        .await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_request(&mut db, request_id).await?))
}
