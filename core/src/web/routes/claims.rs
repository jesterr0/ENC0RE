//! Claim eligibility, creation, editing, cancellation, deletion, history and the
//! title page (the Python core's `enc0re.web.routes.claims`).

use std::collections::{BTreeMap, HashMap};

use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Duration, NaiveDate, Utc};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::activity::{self, claim_details, claim_target};
use crate::blocks::{self, TitleBlock};
use crate::catalog::browse::{SeasonRow, series_seasons};
use crate::claiming::{
    self, Claim, ClaimEdit, MAX_NOTES, MAX_PUBLIC_LABEL, MAX_SEASON, NewClaim, Work, claim_error, locked_claim, require_active,
};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::User;
use crate::releases::{ReleaseDetails, counts_sql, seen_on_map};
use crate::settings;
use crate::time::Ts;
use crate::tracker_requests::{OpenRequest, RequestFilter, RequestRow, list_requests, open_for_work};
use crate::variants::{current_profile, with_qualifiers};
use crate::web::AppState;
use crate::web::extract::{Body, PathParams, QueryParams, check_range, query_int};
use crate::web::session::{CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/claims/check", get(check))
        .route("/claims", post(create))
        .route("/claims/active", get(all_active))
        .route("/claims/history", get(history))
        .route("/claims/{claim_id}", get(claim_detail).patch(edit).delete(delete))
        .route("/claims/{claim_id}/cancel", post(cancel))
        .route("/claims/{claim_id}/completion-request", post(request_completion))
        .route("/claims/{claim_id}/renew", post(renew))
        .route("/claims/{claim_id}/extend", post(extend))
        .route("/me/claims", get(my_claims))
        .route("/titles/{media_type}/{tmdb_id}/history", get(title_history))
}

/// The base variant plus the chosen qualifiers (decision 0003).
pub(super) fn full_key(variant_key: &str, qualifiers: &BTreeMap<String, Option<String>>) -> Result<String, ApiError> {
    with_qualifiers(variant_key, qualifiers)
        .map_err(|_| claim_error(422, "unknown_variant", "That variant is not claimable."))
}

/// Tells a field sent as null (`Some(None)`) from one left out (`None`).
fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(d: D) -> Result<Option<Option<T>>, D::Error> {
    Option::<T>::deserialize(d).map(Some)
}

pub(super) fn check_media_type(errors: &mut ValidationErrors, loc: &[&str], value: &str) {
    if value != "movie" && value != "tv" {
        errors.push(loc, "literal_error", "Input should be 'movie' or 'tv'");
    }
}

pub(super) fn check_len(errors: &mut ValidationErrors, loc: &[&str], value: &str, min: usize, max: usize) {
    let n = value.chars().count();
    if n < min {
        let s = if min == 1 { "" } else { "s" };
        errors.push(loc, "string_too_short", format!("String should have at least {min} character{s}"));
    } else if n > max {
        let s = if max == 1 { "" } else { "s" };
        errors.push(loc, "string_too_long", format!("String should have at most {max} character{s}"));
    }
}

pub(super) fn check_int(errors: &mut ValidationErrors, loc: &[&str], value: Option<i64>, min: i64, max: Option<i64>) {
    let Some(v) = value else { return };
    if v < min {
        errors.push(loc, "greater_than_equal", format!("Input should be greater than or equal to {min}"));
    } else if let Some(max) = max.filter(|m| v > *m) {
        errors.push(loc, "less_than_equal", format!("Input should be less than or equal to {max}"));
    }
}

pub(super) fn check_qualifiers(errors: &mut ValidationErrors, loc: &[&str], count: usize) {
    if count > 8 {
        errors.push(loc, "too_long", format!("Dictionary should have at most 8 items after validation, not {count}"));
    }
}

#[derive(Deserialize)]
struct ClaimIn {
    media_type: String,
    tmdb_id: i64,
    #[serde(default)]
    season_number: Option<i64>,
    variant_key: String,
    #[serde(default)]
    qualifiers: BTreeMap<String, Option<String>>,
    #[serde(default)]
    confirm: bool,
    #[serde(default)]
    confirm_unlisted: bool,
    #[serde(default)]
    notes: Option<String>,
    #[serde(default)]
    public_label: Option<String>,
}

#[derive(Deserialize)]
struct ClaimEditIn {
    #[serde(default, deserialize_with = "present")]
    season_number: Option<Option<i64>>,
    #[serde(default)]
    variant_key: Option<String>,
    #[serde(default)]
    qualifiers: BTreeMap<String, Option<String>>,
    #[serde(default, deserialize_with = "present")]
    notes: Option<Option<String>>,
    #[serde(default, deserialize_with = "present")]
    public_label: Option<Option<String>>,
    #[serde(default)]
    confirm: bool,
    #[serde(default)]
    confirm_unlisted: bool,
}

#[derive(Deserialize)]
struct CancelIn {
    #[serde(default)]
    reason: Option<String>,
}

#[derive(Deserialize)]
struct ExtendIn {
    days: i64,
    reason: String,
}

#[derive(Deserialize)]
struct CompletionRequestIn {
    reason: String,
    #[serde(default)]
    release_url: Option<String>,
}

// ---------------------------------------------------------------- output

#[derive(Serialize)]
pub(super) struct ReleaseOut {
    id: i64,
    title: String,
    first_seen_at: Ts,
}

#[derive(Serialize)]
pub(super) struct EligibilityOut {
    pub(super) title: String,
    pub(super) variant_label: String,
    pub(super) owner: Option<String>,
    pub(super) owner_since: Option<Ts>,
    pub(super) releases: Vec<ReleaseOut>,
    pub(super) existing_release_rule: String,
    pub(super) active_claims: i64,
    pub(super) claim_limit: Option<i64>,
    pub(super) blocked: Option<Value>,
    pub(super) blocked_message: Option<Value>,
    pub(super) needs_confirmation: bool,
    pub(super) listed_seasons: Option<Vec<i32>>,
    pub(super) season_listed: bool,
    pub(super) unlisted_message: Option<String>,
    pub(super) requested_on: Vec<OpenRequest>,
}

/// What completed a claim: the release, the source, and when it was published.
#[derive(Serialize, Clone)]
pub(super) struct CompletionOut {
    pub(super) mode: String,
    pub(super) release_id: Option<i64>,
    pub(super) release_name: Option<String>,
    pub(super) source: Option<String>,
    pub(super) source_item_id: Option<String>,
    pub(super) published_at: Option<Ts>,
    pub(super) url: Option<String>,
}

#[derive(Serialize)]
pub struct ClaimOut {
    pub(super) id: i64,
    pub(super) member: String,
    pub(super) media_type: String,
    pub(super) tmdb_id: i64,
    pub(super) season_number: Option<i32>,
    pub(super) variant_key: String,
    pub(super) variant_label: String,
    pub(super) title: String,
    pub(super) state: String,
    pub(super) created_at: Ts,
    pub(super) renewed_at: Option<Ts>,
    pub(super) expires_at: Option<Ts>,
    /// An active claim expiring within the group's reminder window.
    pub(super) expiring_soon: bool,
    pub(super) closed_at: Option<Ts>,
    pub(super) close_reason: Option<String>,
    pub(super) completion: Option<CompletionOut>,
    pub(super) completion_request_pending: bool,
    /// The owner's private notes: only in answers to the owner.
    pub(super) notes: Option<String>,
    /// Free text every member sees ("REPACK"); matching never reads it.
    pub(super) public_label: Option<String>,
    pub(super) poster_path: Option<String>,
    /// The catalog's year: a movie's release, a series' first air date.
    pub(super) year: Option<i32>,
}

#[derive(Serialize, FromRow)]
struct EventOut {
    kind: String,
    actor: Option<String>,
    reason: Option<String>,
    expires_at: Option<Ts>,
    at: Ts,
}

#[derive(Serialize)]
struct ClaimDetailOut {
    #[serde(flatten)]
    claim: ClaimOut,
    events: Vec<EventOut>,
}

#[derive(FromRow)]
struct CompletionRow {
    id: i64,
    completion_mode: Option<String>,
    release_id: Option<i64>,
    name: Option<String>,
    label: Option<String>,
    source_item_id: Option<String>,
    published_at: Option<DateTime<Utc>>,
    url: Option<String>,
    snapshot: Option<Value>,
}

async fn completions(db: &mut PgConnection, ids: &[i64]) -> sqlx::Result<HashMap<i64, CompletionOut>> {
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let rows: Vec<CompletionRow> = sqlx::query_as(
        "SELECT c.id, c.completion_mode, r.id AS release_id, r.name, rs.label, s.source_item_id, \
                s.published_at, s.url, e.payload -> 'sighting' AS snapshot \
         FROM claim c \
         LEFT JOIN release r ON r.id = c.completed_release_id \
         LEFT JOIN sighting s ON s.id = c.completed_sighting_id \
         LEFT JOIN release_source rs ON rs.id = s.source_id \
         LEFT JOIN outbox_event e ON e.claim_id = c.id AND e.type = 'claim.completed' \
         WHERE c.id = ANY($1)",
    )
    .bind(ids)
    .fetch_all(db)
    .await?;
    let mut out = HashMap::new();
    for r in rows {
        let snapshot = r.snapshot.as_ref().and_then(Value::as_object);
        let published_at = match snapshot.and_then(|s| s.get("published_at")) {
            Some(Value::String(s)) => DateTime::parse_from_rfc3339(s).ok().map(|d| Ts(d.with_timezone(&Utc))),
            Some(_) => None,
            None => r.published_at.map(Ts),
        };
        let url = match snapshot.and_then(|s| s.get("url")) {
            Some(v) => v.as_str().map(str::to_owned),
            None => r.url,
        };
        out.insert(
            r.id,
            CompletionOut {
                mode: r.completion_mode.unwrap_or_default(),
                release_id: r.release_id,
                release_name: r.name,
                source: r.label,
                source_item_id: r.source_item_id,
                published_at,
                url,
            },
        );
    }
    Ok(out)
}

/// Serialize claims, loading labels, usernames and settings once. `viewer`
/// sees the notes on their own claims.
pub async fn claims_out(db: &mut PgConnection, claims: &[Claim], viewer: Option<&User>) -> sqlx::Result<Vec<ClaimOut>> {
    let profile = current_profile(db).await?;
    let user_ids: Vec<i64> = claims.iter().map(|c| c.member_id).collect();
    let names: HashMap<i64, String> = sqlx::query_as::<_, (i64, String)>("SELECT id, username FROM app_user WHERE id = ANY($1)")
        .bind(&user_ids)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect();
    let reminder_days = settings::get(&mut *db, "claims.reminder_days").await?.as_f64().unwrap_or(0.0);
    let reminder = Duration::microseconds((reminder_days * 86_400_000_000.0) as i64);
    let now = Utc::now();
    let completed: Vec<i64> = claims.iter().filter(|c| c.completion_mode.is_some()).map(|c| c.id).collect();
    let mut completions = completions(db, &completed).await?;
    let (types, ids): (Vec<String>, Vec<i64>) = claims.iter().map(|c| (c.media_type.clone(), c.tmdb_id)).unzip();
    let catalog: HashMap<(String, i64), (Option<String>, Option<i32>)> = if claims.is_empty() {
        HashMap::new()
    } else {
        sqlx::query_as::<_, (String, i64, Option<String>, Option<i32>)>(
            "SELECT media_type, tmdb_id, poster_path, extract(year FROM release_date)::int FROM catalog_title \
             WHERE (media_type, tmdb_id) IN (SELECT * FROM unnest($1::text[], $2::bigint[]))",
        )
        .bind(&types)
        .bind(&ids)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .map(|(mt, id, path, year)| ((mt, id), (path, year)))
        .collect()
    };
    Ok(claims
        .iter()
        .map(|c| {
            let own = viewer.is_some_and(|v| v.id == c.member_id);
            let (poster_path, year) = catalog.get(&(c.media_type.clone(), c.tmdb_id)).cloned().unwrap_or_default();
            ClaimOut {
                id: c.id,
                member: names.get(&c.member_id).cloned().unwrap_or_default(),
                media_type: c.media_type.clone(),
                tmdb_id: c.tmdb_id,
                season_number: c.season_number,
                variant_key: c.variant_key.clone(),
                variant_label: profile.label_or_key(&c.variant_key),
                title: c.title_snapshot.clone(),
                state: c.state.clone(),
                created_at: Ts(c.created_at),
                renewed_at: c.renewed_at.map(Ts),
                expires_at: c.expires_at.map(Ts),
                expiring_soon: c.state == "active" && c.expires_at.is_some_and(|e| e - now <= reminder),
                closed_at: c.closed_at.map(Ts),
                close_reason: c.close_reason.clone(),
                completion: completions.remove(&c.id),
                completion_request_pending: own && c.state == "active" && c.completion_requested_at.is_some(),
                notes: if own { c.notes.clone() } else { None },
                public_label: c.public_label.clone(),
                poster_path,
                year,
            }
        })
        .collect())
}

pub(super) async fn claim_out(db: &mut PgConnection, claim: &Claim, viewer: &User) -> sqlx::Result<ClaimOut> {
    Ok(claims_out(db, std::slice::from_ref(claim), Some(viewer)).await?.remove(0))
}

// ---------------------------------------------------------------- handlers

/// What the claim form shows. Uses the same calculation as POST /claims.
/// `qualifier` is repeated, one `key=value` each.
async fn check(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<EligibilityOut>> {
    Ok(Json(eligibility(&state, &authed.user, raw).await?))
}

/// GET /claims/check, validation included (the read API's check too).
pub(super) async fn eligibility(state: &AppState, user: &User, raw: Option<String>) -> ApiResult<EligibilityOut> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let qualifier: Vec<String> = pairs.iter().filter(|(k, _)| k == "qualifier").map(|(_, v)| v.clone()).collect();
    let mut errors = ValidationErrors::default();
    let media_type = one("media_type");
    match &media_type {
        None => errors.push(&["query", "media_type"], "missing", "Field required"),
        Some(mt) => check_media_type(&mut errors, &["query", "media_type"], mt),
    }
    let int = |errors: &mut ValidationErrors, name: &str| -> Option<i64> {
        query_int(errors, name, one(name).as_deref())
    };
    let tmdb_id = int(&mut errors, "tmdb_id");
    if one("tmdb_id").is_none() {
        errors.push(&["query", "tmdb_id"], "missing", "Field required");
    }
    check_int(&mut errors, &["query", "tmdb_id"], tmdb_id, 1, None);
    let variant_key = one("variant_key");
    match &variant_key {
        None => errors.push(&["query", "variant_key"], "missing", "Field required"),
        Some(v) => check_len(&mut errors, &["query", "variant_key"], v, 1, 255),
    }
    let season_number = int(&mut errors, "season_number");
    check_int(&mut errors, &["query", "season_number"], season_number, 0, Some(MAX_SEASON as i64));
    if qualifier.len() > 8 {
        errors.push(
            &["query", "qualifier"],
            "too_long",
            format!("List should have at most 8 items after validation, not {}", qualifier.len()),
        );
    }
    errors.finish()?;
    let (media_type, tmdb_id, variant_key) =
        (media_type.unwrap_or_default(), tmdb_id.unwrap_or_default(), variant_key.unwrap_or_default());
    let season_number = season_number.map(|s| s as i32);
    let chosen: BTreeMap<String, Option<String>> = qualifier
        .iter()
        .map(|q| {
            let (k, v) = q.split_once('=').unwrap_or((q, ""));
            (k.to_owned(), Some(v.to_owned()))
        })
        .collect();
    let key = full_key(&variant_key, &chosen)?;
    let mut db = state.pool.acquire().await?;
    let work = Work { media_type: media_type.clone(), tmdb_id, season_number, variant_key: key.clone() };
    let elig = claiming::check_work(&mut db, user.id, &work).await?;
    let blocked = elig.blocked_reason();
    let requested_on = open_for_work(&mut db, &media_type, tmdb_id, season_number, &key).await?;
    Ok(EligibilityOut {
        blocked: blocked.as_ref().map(|b| b.detail["code"].clone()),
        blocked_message: blocked.as_ref().map(|b| b.detail["message"].clone()),
        needs_confirmation: elig.needs_confirmation(),
        unlisted_message: elig.unlisted_message(season_number),
        title: elig.title,
        variant_label: elig.variant_label,
        owner: elig.owner,
        owner_since: elig.owner_since.map(Ts),
        releases: elig
            .releases
            .into_iter()
            .map(|r| ReleaseOut { id: r.id, title: r.title, first_seen_at: Ts(r.first_seen_at) })
            .collect(),
        existing_release_rule: elig.release_rule,
        active_claims: elig.active_claims,
        claim_limit: elig.claim_limit,
        listed_seasons: elig.listed_seasons,
        season_listed: elig.season_listed,
        requested_on,
    })
}

async fn create(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    Body(body): Body<ClaimIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    check_media_type(&mut errors, &["body", "media_type"], &body.media_type);
    check_int(&mut errors, &["body", "tmdb_id"], Some(body.tmdb_id), 1, None);
    check_int(&mut errors, &["body", "season_number"], body.season_number, 0, Some(MAX_SEASON as i64));
    check_len(&mut errors, &["body", "variant_key"], &body.variant_key, 1, 255);
    check_qualifiers(&mut errors, &["body", "qualifiers"], body.qualifiers.len());
    if let Some(notes) = &body.notes {
        check_len(&mut errors, &["body", "notes"], notes, 0, MAX_NOTES);
    }
    if let Some(label) = &body.public_label {
        check_len(&mut errors, &["body", "public_label"], label, 0, MAX_PUBLIC_LABEL);
    }
    errors.finish()?;
    let key = full_key(&body.variant_key, &body.qualifiers)?;
    let work = Work {
        media_type: body.media_type,
        tmdb_id: body.tmdb_id,
        season_number: body.season_number.map(|s| s as i32),
        variant_key: key,
    };
    let mut tx = state.pool.begin().await?;
    let opts = NewClaim {
        confirm: body.confirm,
        confirm_unlisted: body.confirm_unlisted,
        notes: body.notes.as_deref(),
        public_label: body.public_label.as_deref(),
    };
    let created = claiming::create_claim(&mut tx, &authed.user, &work, opts).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    let out = claim_out(&mut db, &created, &authed.user).await?;
    Ok((StatusCode::CREATED, Json(out)).into_response())
}

/// Change a claim's season, variant, public label or private notes (owner;
/// managers: anyone's, except the notes). Runs the same checks as a new claim.
async fn edit(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
    Body(body): Body<ClaimEditIn>,
) -> ApiResult<Json<ClaimOut>> {
    let mut errors = ValidationErrors::default();
    check_int(&mut errors, &["body", "season_number"], body.season_number.flatten(), 0, Some(MAX_SEASON as i64));
    if let Some(key) = &body.variant_key {
        check_len(&mut errors, &["body", "variant_key"], key, 1, 255);
    }
    check_qualifiers(&mut errors, &["body", "qualifiers"], body.qualifiers.len());
    if let Some(Some(notes)) = &body.notes {
        check_len(&mut errors, &["body", "notes"], notes, 0, MAX_NOTES);
    }
    if let Some(Some(label)) = &body.public_label {
        check_len(&mut errors, &["body", "public_label"], label, 0, MAX_PUBLIC_LABEL);
    }
    errors.finish()?;
    let variant_key = match &body.variant_key {
        Some(key) => Some(full_key(key, &body.qualifiers)?),
        None => None,
    };
    let change = ClaimEdit {
        season_number: body.season_number.map(|s| s.map(|n| n as i32)),
        variant_key,
        notes: body.notes,
        public_label: body.public_label,
        confirm: body.confirm,
        confirm_unlisted: body.confirm_unlisted,
    };
    let mut tx = state.pool.begin().await?;
    let (edited, change) = claiming::edit_claim(&mut tx, claim_id, &authed.user, change).await?;
    if let Some(change) = change.filter(|_| edited.member_id != authed.user.id) {
        let mut details = Map::new();
        details.insert("change".into(), change.into());
        details.extend(claim_details(&mut tx, &edited).await?);
        activity::record(&mut tx, Some(&authed.user), "claim.edited", claim_target(&edited), details).await?;
    }
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claim_out(&mut db, &edited, &authed.user).await?))
}

/// Remove an eligible claim and its history.
async fn delete(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    // Read before the row goes; the entry outlives it.
    let before = Claim::by_id(&mut tx, claim_id).await?;
    let details = match &before {
        Some(c) => claim_details(&mut tx, c).await?,
        None => Map::new(),
    };
    let deleted = claiming::delete_claim(&mut tx, claim_id, &authed.user).await?;
    if let Some(before) = before.filter(|_| deleted.member_id != authed.user.id || deleted.state == "completed") {
        let mut all = Map::new();
        all.insert("state".into(), deleted.state.clone().into());
        all.extend(details);
        activity::record(&mut tx, Some(&authed.user), "claim.deleted", claim_target(&before), all).await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn cancel(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
    Body(body): Body<CancelIn>,
) -> ApiResult<Json<ClaimOut>> {
    let mut errors = ValidationErrors::default();
    if let Some(reason) = &body.reason {
        check_len(&mut errors, &["body", "reason"], reason, 0, 500);
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let canceled = claiming::cancel_claim(&mut tx, claim_id, &authed.user, body.reason.as_deref()).await?;
    // A manager's action; owners' own cancels aren't logged.
    if canceled.member_id != authed.user.id {
        let mut details = Map::new();
        details.insert("reason".into(), json!(body.reason));
        details.extend(claim_details(&mut tx, &canceled).await?);
        activity::record(&mut tx, Some(&authed.user), "claim.canceled", claim_target(&canceled), details).await?;
    }
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claim_out(&mut db, &canceled, &authed.user).await?))
}

/// pydantic's `HttpUrl`: http or https with a host, at most 2083 characters;
/// returned normalized (`https://example.com` becomes `https://example.com/`).
fn http_url(errors: &mut ValidationErrors, loc: &[&str], value: &str) -> Option<String> {
    match url::Url::parse(value) {
        Ok(u) if matches!(u.scheme(), "http" | "https") && u.host().is_some() => {
            if value.chars().count() > 2083 {
                errors.push(loc, "url_too_long", "URL should have at most 2083 characters");
                return None;
            }
            Some(u.to_string())
        }
        Ok(_) => {
            errors.push(loc, "url_scheme", "URL scheme should be 'http' or 'https'");
            None
        }
        Err(e) => {
            errors.push(loc, "url_parsing", format!("Input should be a valid URL, {e}"));
            None
        }
    }
}

async fn request_completion(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
    Body(body): Body<CompletionRequestIn>,
) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    check_len(&mut errors, &["body", "reason"], &body.reason, 1, 500);
    let url = body.release_url.as_deref().and_then(|u| http_url(&mut errors, &["body", "release_url"], u));
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let claim = locked_claim(&mut tx, claim_id).await?;
    if claim.member_id != authed.user.id {
        return Err(claim_error(403, "forbidden", "Only the claim's owner can request completion."));
    }
    require_active(&claim)?;
    if claim.completion_requested_at.is_some() {
        return Err(claim_error(409, "completion_pending", "A completion request is already pending."));
    }
    let reason = body.reason.trim();
    if reason.is_empty() {
        return Err(claim_error(422, "reason_required", "Give a reason for requesting completion."));
    }
    sqlx::query(
        "UPDATE claim SET completion_requested_at = clock_timestamp(), completion_request_reason = $2, \
         completion_request_url = $3 WHERE id = $1",
    )
    .bind(claim.id)
    .bind(reason)
    .bind(url)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn renew(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
) -> ApiResult<Json<ClaimOut>> {
    let mut tx = state.pool.begin().await?;
    let renewed = claiming::renew_claim(&mut tx, claim_id, &authed.user).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claim_out(&mut db, &renewed, &authed.user).await?))
}

async fn extend(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(claim_id): PathParams<i64>,
    Body(body): Body<ExtendIn>,
) -> ApiResult<Json<ClaimOut>> {
    let mut errors = ValidationErrors::default();
    check_int(&mut errors, &["body", "days"], Some(body.days), 1, Some(365));
    check_len(&mut errors, &["body", "reason"], &body.reason, 1, 500);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let extended = claiming::extend_claim(&mut tx, claim_id, &authed.user, body.days, Some(&body.reason)).await?;
    let mut details = Map::new();
    details.insert("days".into(), body.days.into());
    details.insert("reason".into(), body.reason.clone().into());
    details.extend(claim_details(&mut tx, &extended).await?);
    activity::record(&mut tx, Some(&authed.user), "claim.extended", claim_target(&extended), details).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claim_out(&mut db, &extended, &authed.user).await?))
}

async fn claims_where(db: &mut PgConnection, sql_tail: &str, id: Option<i64>) -> sqlx::Result<Vec<Claim>> {
    let sql = format!("SELECT {} FROM claim {sql_tail}", claiming::CLAIM_COLUMNS);
    let q = sqlx::query_as(&sql);
    match id {
        Some(id) => q.bind(id).fetch_all(db).await,
        None => q.fetch_all(db).await,
    }
}

/// Every active claim, soonest expiry first (managers).
async fn all_active(State(state): State<AppState>, Manager(authed): Manager) -> ApiResult<Json<Vec<ClaimOut>>> {
    let mut db = state.pool.acquire().await?;
    let rows = claims_where(&mut db, "WHERE state = 'active' ORDER BY expires_at ASC NULLS LAST, created_at, id", None).await?;
    Ok(Json(claims_out(&mut db, &rows, Some(&authed.user)).await?))
}

/// The member's active claims, soonest expiry first, then newest.
async fn my_claims(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<Vec<ClaimOut>>> {
    let mut db = state.pool.acquire().await?;
    let rows = claims_where(
        &mut db,
        "WHERE member_id = $1 AND state = 'active' ORDER BY expires_at ASC NULLS LAST, created_at DESC, id DESC",
        Some(authed.user.id),
    )
    .await?;
    Ok(Json(claims_out(&mut db, &rows, Some(&authed.user)).await?))
}

// ---------------------------------------------------------------- history

#[derive(Deserialize)]
struct HistoryParams {
    #[serde(default)]
    everyone: bool,
    member: Option<String>,
    state: Option<String>,
    media_type: Option<String>,
    q: Option<String>,
    sort: Option<String>,
    page: Option<i64>,
    page_size: Option<i64>,
}

#[derive(Serialize)]
struct HistoryPageOut {
    total: i64,
    page: i64,
    page_size: i64,
    items: Vec<ClaimOut>,
}

fn literal(errors: &mut ValidationErrors, name: &str, value: Option<&str>, allowed: &[&str]) {
    if let Some(v) = value.filter(|v| !allowed.contains(v)) {
        let _ = v;
        let quoted: Vec<String> = allowed.iter().map(|a| format!("'{a}'")).collect();
        let expected = match quoted.as_slice() {
            [a, b] => format!("{a} or {b}"),
            [rest @ .., last] => format!("{} or {last}", rest.join(", ")),
            [] => String::new(),
        };
        errors.push(&["query", name], "literal_error", format!("Input should be {expected}"));
    }
}

/// Claims in every state, newest first unless `sort` says otherwise. `q`
/// matches the title. Members see their own unless `everyone`.
async fn history(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    QueryParams(p): QueryParams<HistoryParams>,
) -> ApiResult<Json<HistoryPageOut>> {
    let mut errors = ValidationErrors::default();
    if let Some(m) = &p.member {
        check_len(&mut errors, &["query", "member"], m, 0, 64);
    }
    literal(&mut errors, "state", p.state.as_deref(), &["active", "completed", "canceled", "expired"]);
    literal(&mut errors, "media_type", p.media_type.as_deref(), &["movie", "tv"]);
    if let Some(q) = &p.q {
        check_len(&mut errors, &["query", "q"], q, 0, 100);
    }
    literal(&mut errors, "sort", p.sort.as_deref(), &["newest", "oldest", "title", "closed"]);
    check_range(&mut errors, "page", p.page, 1, 100_000);
    check_range(&mut errors, "page_size", p.page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (p.page.unwrap_or(1), p.page_size.unwrap_or(50));
    let mut conds: Vec<String> = Vec::new();
    let mut binds: Vec<String> = Vec::new();
    let bind = |value: String, binds: &mut Vec<String>| {
        binds.push(value);
        format!("${}", binds.len() + 1)
    };
    if let Some(member) = p.member.as_deref().filter(|m| !m.is_empty()) {
        let n = bind(member.to_lowercase(), &mut binds);
        conds.push(format!("lower(a.username) = {n}"));
    } else if !p.everyone {
        conds.push("c.member_id = $1".into());
    }
    if let Some(s) = p.state.as_deref().filter(|s| !s.is_empty()) {
        let n = bind(s.to_owned(), &mut binds);
        conds.push(format!("c.state = {n}"));
    }
    if let Some(mt) = p.media_type.as_deref().filter(|s| !s.is_empty()) {
        let n = bind(mt.to_owned(), &mut binds);
        conds.push(format!("c.media_type = {n}"));
    }
    if let Some(q) = p.q.as_deref().map(str::trim).filter(|q| !q.is_empty()) {
        let escaped = q.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_");
        let n = bind(format!("%{escaped}%"), &mut binds);
        conds.push(format!("c.title_snapshot ILIKE {n} ESCAPE '\\'"));
    }
    let wh = if conds.is_empty() { "true".to_owned() } else { conds.join(" AND ") };
    let order = match p.sort.as_deref().unwrap_or("newest") {
        "oldest" => "c.created_at ASC, c.id ASC",
        "title" => "lower(c.title_snapshot), c.season_number ASC NULLS FIRST, c.id",
        "closed" => "c.closed_at DESC NULLS FIRST, c.id DESC",
        _ => "c.created_at DESC, c.id DESC",
    };
    let from = format!("FROM claim c JOIN app_user a ON a.id = c.member_id WHERE {wh}");
    let mut db = state.pool.acquire().await?;
    let count_sql = format!("SELECT count(*) {from} AND $1::bigint IS NOT NULL");
    let mut count = sqlx::query_scalar::<_, i64>(&count_sql).bind(authed.user.id);
    for b in &binds {
        count = count.bind(b);
    }
    let total = count.fetch_one(&mut *db).await?;
    let columns: Vec<String> = claiming::CLAIM_COLUMNS.split(", ").map(|c| format!("c.{}", c.trim())).collect();
    let rows_sql = format!(
        "SELECT {} {from} AND $1::bigint IS NOT NULL ORDER BY {order} LIMIT {page_size} OFFSET {}",
        columns.join(", "),
        (page - 1) * page_size
    );
    let mut rows = sqlx::query_as::<_, Claim>(&rows_sql).bind(authed.user.id);
    for b in &binds {
        rows = rows.bind(b);
    }
    let claims = rows.fetch_all(&mut *db).await?;
    let items = claims_out(&mut db, &claims, Some(&authed.user)).await?;
    Ok(Json(HistoryPageOut { total, page, page_size, items }))
}

async fn events(db: &mut PgConnection, claim_ids: &[i64]) -> sqlx::Result<HashMap<i64, Vec<EventOut>>> {
    #[derive(FromRow)]
    struct Row {
        claim_id: i64,
        #[sqlx(flatten)]
        event: EventOut,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT e.claim_id, e.kind, a.username AS actor, e.reason, e.expires_at, e.at \
         FROM claim_event e LEFT JOIN app_user a ON a.id = e.actor_id \
         WHERE e.claim_id = ANY($1) ORDER BY e.at, e.id",
    )
    .bind(claim_ids)
    .fetch_all(db)
    .await?;
    let mut out: HashMap<i64, Vec<EventOut>> = claim_ids.iter().map(|id| (*id, Vec::new())).collect();
    for r in rows {
        out.entry(r.claim_id).or_default().push(r.event);
    }
    Ok(out)
}

async fn details(db: &mut PgConnection, claims: &[Claim], viewer: &User) -> sqlx::Result<Vec<ClaimDetailOut>> {
    let ids: Vec<i64> = claims.iter().map(|c| c.id).collect();
    let mut events = events(db, &ids).await?;
    Ok(claims_out(db, claims, Some(viewer))
        .await?
        .into_iter()
        .map(|claim| {
            let events = events.remove(&claim.id).unwrap_or_default();
            ClaimDetailOut { claim, events }
        })
        .collect())
}

async fn claim_detail(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(claim_id): PathParams<i64>,
) -> ApiResult<Json<ClaimDetailOut>> {
    let mut db = state.pool.acquire().await?;
    let claim = Claim::by_id(&mut db, claim_id).await?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such claim."))?;
    Ok(Json(details(&mut db, &[claim], &authed.user).await?.remove(0)))
}

// ---------------------------------------------------------------- title page

#[derive(Serialize, FromRow)]
struct GroupPartOut {
    name: Option<String>,
    part_order: Option<f64>,
    episode_count: Option<i32>,
    first_season_number: Option<i32>,
    first_episode_number: Option<i32>,
    last_season_number: Option<i32>,
    last_episode_number: Option<i32>,
    air_date: Option<NaiveDate>,
}

/// Another way TMDB splits the series (decision 0002). Display only.
#[derive(Serialize)]
struct EpisodeGroupOut {
    id: String,
    name: Option<String>,
    #[serde(rename = "type")]
    group_type: Option<i16>,
    parts: Vec<GroupPartOut>,
}

#[derive(FromRow)]
struct CatalogEntry {
    title: Option<String>,
    original_title: Option<String>,
    release_date: Option<NaiveDate>,
    poster_path: Option<String>,
    imdb_id: Option<String>,
    overview: Option<String>,
    tagline: Option<String>,
    vote_average: Option<f64>,
    vote_count: Option<i64>,
    status: Option<String>,
    runtime: Option<i32>,
    episode_count: Option<i32>,
    popularity: Option<f64>,
    original_language: Option<String>,
    origin_country: Option<String>,
    series_type: Option<String>,
    last_air_date: Option<NaiveDate>,
}

#[derive(Serialize)]
struct TitleHistoryOut {
    media_type: String,
    tmdb_id: i64,
    title: Option<String>,
    original_title: Option<String>,
    release_date: Option<NaiveDate>,
    poster_path: Option<String>,
    imdb_id: Option<String>,
    overview: Option<String>,
    tagline: Option<String>,
    vote_average: Option<f64>,
    vote_count: Option<i64>,
    status: Option<String>,
    runtime: Option<i32>,
    episode_count: Option<i32>,
    popularity: Option<f64>,
    original_language: Option<String>,
    origin_countries: Vec<String>,
    series_type: Option<String>,
    last_air_date: Option<NaiveDate>,
    genres: Vec<String>,
    in_catalog: bool,
    seasons: Vec<SeasonRow>,
    episode_groups: Vec<EpisodeGroupOut>,
    claims: Vec<ClaimDetailOut>,
    releases: Vec<Value>,
    blocks: Vec<TitleBlock>,
    requests: Vec<RequestRow>,
}

#[derive(FromRow)]
struct GroupPartRow {
    group_id: String,
    group_name: Option<String>,
    group_type: Option<i16>,
    #[sqlx(flatten)]
    part: GroupPartOut,
}

/// (id, season, variant key, title, name, first seen) of a release on the title page.
type TitleReleaseRow = (i64, Option<i32>, String, String, Option<String>, DateTime<Utc>);

/// Every claim and release for a title, across seasons and variants.
async fn title_history(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams((media_type, tmdb_id)): PathParams<(String, i64)>,
) -> ApiResult<Json<TitleHistoryOut>> {
    let mut errors = ValidationErrors::default();
    check_media_type(&mut errors, &["path", "media_type"], &media_type);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let entry: Option<CatalogEntry> = sqlx::query_as(
        "SELECT title, original_title, release_date, poster_path, imdb_id, overview, tagline, vote_average, \
                vote_count, status, runtime, episode_count, popularity, original_language, origin_country, \
                series_type, last_air_date \
         FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2",
    )
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_optional(&mut *db)
    .await?;
    let claims: Vec<Claim> = sqlx::query_as(&format!(
        "SELECT {} FROM claim WHERE media_type = $1 AND tmdb_id = $2 \
         ORDER BY season_number NULLS FIRST, created_at DESC, id DESC",
        claiming::CLAIM_COLUMNS
    ))
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_all(&mut *db)
    .await?;
    // Left the catalog: fall back to the name recorded with a claim.
    let title = entry.as_ref().and_then(|e| e.title.clone()).or_else(|| claims.first().map(|c| c.title_snapshot.clone()));
    if title.is_none() {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Unknown title."));
    }
    let tv = media_type == "tv";
    let seasons = if tv { series_seasons(&mut db, tmdb_id).await? } else { Vec::new() };
    let mut episode_groups: Vec<EpisodeGroupOut> = Vec::new();
    if tv {
        let parts: Vec<GroupPartRow> = sqlx::query_as(
            "SELECT group_id, group_name, group_type, name, part_order, episode_count, first_season_number, \
                    first_episode_number, last_season_number, last_episode_number, air_date \
             FROM catalog_episode_group_part WHERE series_id = $1 \
             ORDER BY group_type NULLS LAST, group_name, group_id, part_order NULLS LAST",
        )
        .bind(tmdb_id)
        .fetch_all(&mut *db)
        .await?;
        for p in parts {
            match episode_groups.iter_mut().find(|g| g.id == p.group_id) {
                Some(group) => group.parts.push(p.part),
                None => episode_groups.push(EpisodeGroupOut {
                    id: p.group_id,
                    name: p.group_name,
                    group_type: p.group_type,
                    parts: vec![p.part],
                }),
            }
        }
    }
    let genres: Vec<String> = sqlx::query_scalar(
        "SELECT g.name FROM catalog_genre g JOIN catalog_title_genre tg \
           ON tg.media_type = g.media_type AND tg.genre_id = g.id \
         WHERE tg.media_type = $1 AND tg.tmdb_id = $2 AND g.name IS NOT NULL ORDER BY g.name",
    )
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_all(&mut *db)
    .await?;
    let profile = current_profile(&mut db).await?;
    let release_rows: Vec<TitleReleaseRow> = sqlx::query_as(&format!(
        "SELECT r.id, r.season_number, r.variant_key, r.title_snapshot, r.name, r.first_seen_at FROM release r \
         WHERE r.media_type = $1 AND r.tmdb_id = $2 AND {} \
         ORDER BY r.season_number NULLS FIRST, r.first_seen_at",
        counts_sql("r")
    ))
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_all(&mut *db)
    .await?;
    let ids: Vec<i64> = release_rows.iter().map(|r| r.0).collect();
    let mut seen = seen_on_map(&mut db, &ids).await?;
    let titles = [title.as_deref(), entry.as_ref().and_then(|e| e.original_title.as_deref())];
    let releases = release_rows
        .into_iter()
        .map(|(id, season, key, title, name, first_seen_at)| {
            let seen_on: Vec<Value> = seen
                .remove(&id)
                .unwrap_or_default()
                .into_iter()
                .map(|x| json!({"source": x.source, "source_label": x.source_label, "name": x.name, "url": x.url, "withdrawn": x.withdrawn}))
                .collect();
            json!({
                "id": id,
                "season_number": season,
                "variant_key": key,
                "variant_label": profile.label_or_key(&key),
                "title": title,
                "details": ReleaseDetails::of(&profile, &key, name.as_deref(), &titles),
                "name": name,
                "first_seen_at": Ts(first_seen_at),
                "seen_on": seen_on,
            })
        })
        .collect();
    let claims = details(&mut db, &claims, &authed.user).await?;
    let blocks = blocks::for_title(&mut db, &media_type, tmdb_id).await?;
    let filter = RequestFilter { title: Some((media_type.clone(), tmdb_id)), ..Default::default() };
    let (_, requests) = list_requests(&mut db, &filter, 1, 50, &profile).await?;
    let e = entry.as_ref();
    Ok(Json(TitleHistoryOut {
        media_type,
        tmdb_id,
        title,
        original_title: e.and_then(|e| e.original_title.clone()),
        release_date: e.and_then(|e| e.release_date),
        poster_path: e.and_then(|e| e.poster_path.clone()),
        imdb_id: e.and_then(|e| e.imdb_id.clone()),
        overview: e.and_then(|e| e.overview.clone()),
        tagline: e.and_then(|e| e.tagline.clone()),
        vote_average: e.and_then(|e| e.vote_average),
        vote_count: e.and_then(|e| e.vote_count),
        status: e.and_then(|e| e.status.clone()),
        runtime: e.and_then(|e| e.runtime),
        episode_count: e.and_then(|e| e.episode_count),
        popularity: e.and_then(|e| e.popularity),
        original_language: e.and_then(|e| e.original_language.clone()),
        origin_countries: e
            .and_then(|e| e.origin_country.as_deref())
            .map(|c| c.split(',').filter(|c| !c.is_empty()).map(str::to_owned).collect())
            .unwrap_or_default(),
        series_type: e.and_then(|e| e.series_type.clone()),
        last_air_date: e.and_then(|e| e.last_air_date),
        genres,
        in_catalog: entry.is_some(),
        seasons,
        episode_groups,
        claims,
        releases,
        blocks,
        requests,
    }))
}
