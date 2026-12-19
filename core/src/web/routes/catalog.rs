//! Browse, title search, genres, variants, qualifiers, and catalog sync status
//! (the Python core's `enc0re.web.routes.catalog`).

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Duration, Utc};
use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgConnection};

use crate::activity;
use crate::catalog::browse::{browse, BrowsePage, BrowseQuery, MAX_PAGE_SIZE};
use crate::catalog::search::{search_titles, SearchHit, MAX_LIMIT};
use crate::releases::releases_for_titles;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::settings;
use crate::variants::{add_custom_value, current_profile, MAX_ALIASES};
use crate::web::extract::{check_range, Body, PathParams, QueryParams};
use crate::web::session::{Admin, CurrentUser};
use crate::web::AppState;

pub const SYNC_LOCK_ID: i64 = 7_340_003;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/browse", get(browse_catalog))
        .route("/search", get(search_catalog))
        .route("/genres", get(list_genres))
        .route("/variants", get(list_variants))
        .route("/qualifiers", get(list_qualifiers))
        .route("/qualifiers/{qualifier_key}/values", post(add_qualifier_value))
        .route("/catalog/status", get(catalog_status))
        .route("/catalog/refresh", post(request_refresh))
}

#[derive(Deserialize)]
struct MediaTypeQuery {
    media_type: String,
}

pub fn media_type_error(field: &str) -> ApiError {
    ValidationErrors::default()
        .field(&["query", field], "literal_error", "Input should be 'movie' or 'tv'")
        .into_error()
}

#[derive(Deserialize)]
struct BrowseParams {
    media_type: String,
    variant: String,
    availability: Option<String>,
    genre: Option<i64>,
    year_from: Option<i64>,
    year_to: Option<i64>,
    #[serde(default)]
    include_specials: bool,
    page: Option<i64>,
    page_size: Option<i64>,
    group: Option<String>,
    #[serde(default)]
    requested_only: bool,
}

fn literal_error(errors: &mut ValidationErrors, field: &str, value: Option<&str>, allowed: &[&str]) {
    if let Some(v) = value {
        if !allowed.contains(&v) {
            let expected = match allowed {
                [a, b] => format!("'{a}' or '{b}'"),
                _ => allowed.iter().map(|a| format!("'{a}'")).collect::<Vec<_>>().join(", "),
            };
            errors.push(&["query", field], "literal_error", format!("Input should be {expected}"));
        }
    }
}

async fn browse_catalog(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    QueryParams(p): QueryParams<BrowseParams>,
) -> ApiResult<Json<BrowsePage>> {
    let mut errors = ValidationErrors::default();
    literal_error(&mut errors, "media_type", Some(&p.media_type), &["movie", "tv"]);
    literal_error(&mut errors, "availability", p.availability.as_deref(), &["needs", "all"]);
    check_range(&mut errors, "year_from", p.year_from, 1870, 2200);
    check_range(&mut errors, "year_to", p.year_to, 1870, 2200);
    check_range(&mut errors, "page", p.page, 1, 100_000);
    check_range(&mut errors, "page_size", p.page_size, 1, MAX_PAGE_SIZE);
    literal_error(&mut errors, "group", p.group.as_deref(), &["season", "series"]);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let scope = settings::media_type_scope(&p.media_type).unwrap_or_default();
    if !settings::enabled_scopes(&mut *db).await?.iter().any(|s| s == scope) {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, if p.media_type == "movie" {
            "This group does not claim movies."
        } else {
            "This group does not claim seasons."
        }));
    }
    if !current_profile(&mut db).await?.has_key(&p.variant) {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, "Unknown variant."));
    }
    let mut q = BrowseQuery::new(&p.media_type, &p.variant);
    q.availability = p.availability.unwrap_or_else(|| "needs".into());
    q.genre_id = p.genre;
    q.year_from = p.year_from.map(|y| y as i32);
    q.year_to = p.year_to.map(|y| y as i32);
    q.include_specials = p.include_specials;
    q.requested_only = p.requested_only;
    q.group_series = p.group.as_deref() == Some("series");
    q.page = p.page.unwrap_or(1);
    q.page_size = p.page_size.unwrap_or(50);
    Ok(Json(browse(&mut db, &q).await?))
}

#[derive(Deserialize)]
struct SearchParams {
    q: String,
    limit: Option<i64>,
    #[serde(default)]
    with_releases: bool,
}

#[derive(Serialize)]
struct SearchSeenOnOut {
    source: String,
    source_label: String,
    url: Option<String>,
    withdrawn: bool,
}

#[derive(Serialize)]
struct SearchReleaseOut {
    id: i64,
    season_number: Option<i32>,
    variant_label: String,
    name: Option<String>,
    seen_on: Vec<SearchSeenOnOut>,
}

#[derive(Serialize)]
struct SearchHitOut {
    #[serde(flatten)]
    hit: SearchHit,
    /// Newest releases of the title and where each was seen; only with `with_releases`.
    release_list: Vec<SearchReleaseOut>,
}

/// Titles by name, TMDB link or ID, or IMDb ID; only media types the group claims.
async fn search_catalog(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    QueryParams(p): QueryParams<SearchParams>,
) -> ApiResult<Json<Vec<SearchHitOut>>> {
    let mut errors = ValidationErrors::default();
    if p.q.chars().count() > 200 {
        errors.push(&["query", "q"], "string_too_long", "String should have at most 200 characters");
    }
    check_range(&mut errors, "limit", p.limit, 1, MAX_LIMIT);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let scopes = settings::enabled_scopes(&mut *db).await?;
    let media_types: Vec<String> = ["movie", "tv"]
        .into_iter()
        .filter(|mt| settings::media_type_scope(mt).is_some_and(|s| scopes.iter().any(|x| x == s)))
        .map(str::to_owned)
        .collect();
    let hits = search_titles(&mut db, &p.q, &media_types, p.limit.unwrap_or(10)).await?;
    let mut found = if p.with_releases {
        let titles: Vec<(String, i64)> =
            hits.iter().filter(|h| h.releases > 0).map(|h| (h.media_type.clone(), h.tmdb_id)).collect();
        releases_for_titles(&mut db, &titles, 12).await?
    } else {
        Default::default()
    };
    let out = hits
        .into_iter()
        .map(|hit| {
            let release_list = found
                .remove(&(hit.media_type.clone(), hit.tmdb_id))
                .unwrap_or_default()
                .into_iter()
                .map(|r| SearchReleaseOut {
                    id: r.id,
                    season_number: r.season_number,
                    variant_label: r.variant_label,
                    name: r.name,
                    seen_on: r
                        .seen_on
                        .into_iter()
                        .map(|s| SearchSeenOnOut {
                            source: s.source,
                            source_label: s.source_label,
                            url: s.url,
                            withdrawn: s.withdrawn,
                        })
                        .collect(),
                })
                .collect();
            SearchHitOut { hit, release_list }
        })
        .collect();
    Ok(Json(out))
}

#[derive(Serialize, FromRow)]
struct GenreOut {
    id: i32,
    name: Option<String>,
}

async fn list_genres(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    QueryParams(q): QueryParams<MediaTypeQuery>,
) -> ApiResult<Json<Vec<GenreOut>>> {
    if q.media_type != "movie" && q.media_type != "tv" {
        return Err(media_type_error("media_type"));
    }
    let rows = sqlx::query_as("SELECT id, name FROM catalog_genre WHERE media_type = $1 ORDER BY name")
        .bind(&q.media_type)
        .fetch_all(&state.pool)
        .await?;
    Ok(Json(rows))
}

#[derive(Serialize)]
struct VariantOut {
    key: String,
    label: String,
}

/// Claimable variants of the current profile, in the order the manager defined.
async fn list_variants(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
) -> ApiResult<Json<Vec<VariantOut>>> {
    let mut db = state.pool.acquire().await?;
    let profile = current_profile(&mut db).await?;
    Ok(Json(profile.variants.into_iter().map(|v| VariantOut { key: v.key, label: v.label }).collect()))
}

#[derive(Serialize)]
struct QualifierValueOut {
    key: String,
    label: String,
    aliases: Vec<String>,
    /// Typed in by a member rather than listed by a manager.
    custom: bool,
}

#[derive(Serialize)]
struct QualifierOut {
    key: String,
    label: String,
    values: Vec<QualifierValueOut>,
}

/// Optional qualifiers (cuts, extras) any variant may carry when claimed.
async fn list_qualifiers(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
) -> ApiResult<Json<Vec<QualifierOut>>> {
    let mut db = state.pool.acquire().await?;
    let profile = current_profile(&mut db).await?;
    let out = profile
        .definition
        .qualifiers
        .iter()
        .map(|q| QualifierOut {
            key: q.key.clone(),
            label: q.label.clone(),
            values: q
                .values
                .iter()
                .map(|v| QualifierValueOut {
                    key: v.key.clone(),
                    label: v.label.clone(),
                    aliases: v.aliases.clone(),
                    custom: profile.custom.contains(&(q.key.clone(), v.key.clone())),
                })
                .collect(),
        })
        .collect();
    Ok(Json(out))
}

#[derive(Deserialize)]
struct CustomValueIn {
    label: String,
    /// More spellings of the cut as release names write it.
    #[serde(default)]
    aliases: Vec<String>,
}

/// Add a cut (or other qualifier value) that isn't on the list, then claim with
/// it. A label already on the list returns that value (200) instead of a new one.
async fn add_qualifier_value(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(qualifier_key): PathParams<String>,
    Body(body): Body<CustomValueIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    let length = body.label.chars().count();
    if length < 1 {
        errors.push(&["body", "label"], "string_too_short", "String should have at least 1 character");
    } else if length > 40 {
        errors.push(&["body", "label"], "string_too_long", "String should have at most 40 characters");
    }
    if body.aliases.len() > MAX_ALIASES {
        errors.push(
            &["body", "aliases"],
            "too_long",
            format!("List should have at most {MAX_ALIASES} items after validation, not {}", body.aliases.len()),
        );
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let (value, created) =
        match add_custom_value(&mut tx, &qualifier_key, &body.label, &body.aliases, Some(authed.user.id)).await? {
            Ok(found) => found,
            Err((status, message)) => {
                let status = StatusCode::from_u16(status).unwrap_or(StatusCode::UNPROCESSABLE_ENTITY);
                return Err(ApiError::new(status, message));
            }
        };
    let profile = current_profile(&mut tx).await?;
    tx.commit().await?;
    let out = QualifierValueOut {
        custom: profile.custom.contains(&(qualifier_key.clone(), value.key.clone())),
        key: value.key,
        label: value.label,
        aliases: value.aliases,
    };
    let status = if created { StatusCode::CREATED } else { StatusCode::OK };
    Ok((status, Json(out)).into_response())
}

#[derive(FromRow)]
struct SyncState {
    requested_at: Option<DateTime<Utc>>,
    last_started_at: Option<DateTime<Utc>>,
    last_success_at: Option<DateTime<Utc>>,
    last_error_at: Option<DateTime<Utc>>,
    last_error: Option<String>,
    title_count: Option<i64>,
    season_count: Option<i64>,
    duration_seconds: Option<f64>,
}

#[derive(Serialize)]
struct CatalogStatusOut {
    configured: bool,
    running: bool,
    next_at: Option<DateTime<Utc>>,
    requested_at: Option<DateTime<Utc>>,
    last_started_at: Option<DateTime<Utc>>,
    last_success_at: Option<DateTime<Utc>>,
    last_error_at: Option<DateTime<Utc>>,
    last_error: Option<String>,
    title_count: Option<i64>,
    season_count: Option<i64>,
    duration_seconds: Option<f64>,
}

/// When the worker refreshes the catalog next.
async fn catalog_next_run(db: &mut PgConnection, s: &SyncState, now: DateTime<Utc>) -> sqlx::Result<DateTime<Utc>> {
    if s.requested_at.is_some() {
        return Ok(now);
    }
    let Some(last_attempt) = s.last_success_at.into_iter().chain(s.last_error_at).max() else {
        return Ok(now);
    };
    let hours = settings::get(db, "catalog.refresh_interval_hours").await?.as_f64().unwrap_or(6.0);
    let minutes = |m: f64| Duration::microseconds((m * 60_000_000.0).round() as i64);
    if s.last_error_at == Some(last_attempt) {
        return Ok(last_attempt + minutes((hours * 60.0).min(30.0)));
    }
    Ok(last_attempt + minutes(hours * 60.0))
}

async fn status_of(state: &AppState, db: &mut PgConnection) -> sqlx::Result<CatalogStatusOut> {
    let s: SyncState = sqlx::query_as(
        "SELECT requested_at, last_started_at, last_success_at, last_error_at, last_error, \
         title_count, season_count, duration_seconds FROM catalog_sync_state WHERE id = 1",
    )
    .fetch_one(&mut *db)
    .await?;
    let configured = !state.config.catalog_database_url.is_empty();
    // A refresh can be started by the worker or the CLI. Postgres releases its
    // session lock even if the runner stops before updating the status row.
    let running = configured
        && sqlx::query_scalar::<_, bool>(
            "SELECT EXISTS (SELECT 1 FROM pg_locks \
             WHERE locktype = 'advisory' AND granted \
             AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) \
             AND classid = $1 AND objid = $2 AND objsubid = 1)",
        )
        .bind((SYNC_LOCK_ID >> 32) as u32 as i64)
        .bind((SYNC_LOCK_ID & 0xFFFF_FFFF) as i64)
        .fetch_one(&mut *db)
        .await?;
    let next_at = if configured { Some(catalog_next_run(db, &s, Utc::now()).await?) } else { None };
    Ok(CatalogStatusOut {
        configured,
        running,
        next_at,
        requested_at: s.requested_at,
        last_started_at: s.last_started_at,
        last_success_at: s.last_success_at,
        last_error_at: s.last_error_at,
        last_error: s.last_error.map(|_| "Catalog refresh failed. See the worker logs.".to_owned()),
        title_count: s.title_count,
        season_count: s.season_count,
        duration_seconds: s.duration_seconds,
    })
}

async fn catalog_status(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
) -> ApiResult<Json<CatalogStatusOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(status_of(&state, &mut db).await?))
}

/// Ask the worker to refresh the catalog on its next poll.
async fn request_refresh(State(state): State<AppState>, Admin(authed): Admin) -> ApiResult<Response> {
    let mut tx = state.pool.begin().await?;
    sqlx::query("UPDATE catalog_sync_state SET requested_at = now() WHERE id = 1").execute(&mut *tx).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "settings.catalog_refresh", activity::Target::site())
        .await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok((StatusCode::ACCEPTED, Json(status_of(&state, &mut db).await?)).into_response())
}
