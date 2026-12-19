//! Suggestions with release readiness, and personal hides (the Python core's
//! `enc0re.web.routes.suggestions`).

use axum::body::Bytes;
use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::NaiveDate;
use serde::Serialize;
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};

use crate::catalog::browse::{BrowseItem, BrowseQuery, MAX_PAGE_SIZE, browse};
use crate::catalog::suggestions::{SuggestionQuery, ranked_suggestions};
use crate::claiming::MAX_SEASON;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::settings;
use crate::variants::current_profile;
use crate::web::AppState;
use crate::web::extract::{check_range, query_int};
use crate::web::pyval::{self, Loc, at, json_body};
use crate::web::session::CurrentUser;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/suggestions", get(suggestions))
        .route("/suggestions/hide", post(hide))
        .route("/suggestions/unhide", post(unhide))
        .route("/suggestions/hidden", get(hidden))
}

const MAX_HIDDEN_PER_MEMBER: i64 = 10_000;

#[derive(Serialize)]
struct SuggestionOut {
    media_type: String,
    tmdb_id: i64,
    title: Option<String>,
    release_date: Option<NaiveDate>,
    popularity: Option<f64>,
    poster_path: Option<String>,
    season_number: Option<i32>,
    season_name: Option<String>,
    episode_count: Option<i32>,
    air_date: Option<NaiveDate>,
    listed: Option<bool>,
    state: &'static str,
    claimed_by: Option<String>,
    blocked_reason: Option<String>,
    request: Option<Value>,
    reason: Option<String>,
    available_on: Option<NaiveDate>,
    evidence: Option<String>,
    requested_variant: Option<String>,
}

impl From<BrowseItem> for SuggestionOut {
    fn from(b: BrowseItem) -> Self {
        SuggestionOut {
            media_type: b.media_type,
            tmdb_id: b.tmdb_id,
            title: b.title,
            release_date: b.release_date,
            popularity: b.popularity,
            poster_path: b.poster_path,
            season_number: b.season_number,
            season_name: b.season_name,
            episode_count: b.episode_count,
            air_date: b.air_date,
            listed: b.listed,
            state: b.state,
            claimed_by: b.claimed_by,
            blocked_reason: b.blocked_reason,
            request: b.request,
            reason: None,
            available_on: None,
            evidence: None,
            requested_variant: None,
        }
    }
}

#[derive(Serialize)]
struct SuggestionsOut {
    /// Ranked suggestions always know it; the per-variant view only on its last page.
    total: Option<i64>,
    page: i64,
    page_size: i64,
    has_more: bool,
    items: Vec<SuggestionOut>,
    readiness_available: Option<bool>,
}

fn unprocessable(message: &str) -> ApiError {
    ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, message)
}

async fn suggestions(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<SuggestionsOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let query_loc = |name: &str| pyval::loc(&["query", name]);
    let mut errors = ValidationErrors::default();
    let media_type = match one("media_type") {
        None => {
            errors.push(&["query", "media_type"], "missing", "Field required");
            None
        }
        Some(m) => pyval::literal(&mut errors, &query_loc("media_type"), &Value::String(m), &["movie", "tv"]),
    };
    let variant = one("variant");
    let has_variant = one("has_variant");
    let genre = query_int(&mut errors, "genre", one("genre").as_deref());
    let year_from = query_int(&mut errors, "year_from", one("year_from").as_deref());
    check_range(&mut errors, "year_from", year_from, 1870, 2200);
    let year_to = query_int(&mut errors, "year_to", one("year_to").as_deref());
    check_range(&mut errors, "year_to", year_to, 1870, 2200);
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, MAX_PAGE_SIZE);
    let group = match one("group") {
        Some(g) => pyval::literal(&mut errors, &query_loc("group"), &Value::String(g), &["season", "series"]),
        None => Some("season".to_owned()),
    };
    let requested_only = match one("requested_only") {
        Some(r) => pyval::boolean(&mut errors, &query_loc("requested_only"), &Value::String(r)),
        None => Some(false),
    };
    errors.finish()?;
    let (Some(media_type), Some(group), Some(requested_only)) = (media_type, group, requested_only) else {
        unreachable!("valid query values are set")
    };
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(50));

    let mut db = state.pool.acquire().await?;
    let scope = settings::media_type_scope(&media_type).unwrap_or_default();
    if !settings::enabled_scopes(&mut *db).await?.iter().any(|s| s == scope) {
        return Err(unprocessable("That scope is not claimable."));
    }
    let profile = current_profile(&mut db).await?;
    if variant.is_none() && has_variant.is_none() {
        let q = SuggestionQuery {
            media_type,
            hidden_for: authed.user.id,
            group_series: group == "series",
            requested_only,
            genre_id: genre,
            year_from: year_from.map(|y| y as i32),
            year_to: year_to.map(|y| y as i32),
            page,
            page_size,
        };
        let keys = profile.keys().into_iter().map(str::to_owned).collect();
        let ranked = ranked_suggestions(&mut db, &q, keys).await?;
        return Ok(Json(SuggestionsOut {
            total: Some(ranked.total),
            page,
            page_size,
            has_more: page * page_size < ranked.total,
            readiness_available: Some(ranked.readiness_available),
            items: ranked
                .items
                .into_iter()
                .map(|s| SuggestionOut {
                    media_type: s.media_type,
                    tmdb_id: s.tmdb_id,
                    title: s.title,
                    release_date: s.release_date,
                    popularity: s.popularity,
                    poster_path: s.poster_path,
                    season_number: s.season_number,
                    season_name: s.season_name,
                    episode_count: s.episode_count,
                    air_date: s.air_date,
                    listed: s.listed,
                    state: "open",
                    claimed_by: None,
                    blocked_reason: None,
                    request: s.request,
                    reason: s.reason,
                    available_on: s.available_on,
                    evidence: s.evidence,
                    requested_variant: s.requested_variant,
                })
                .collect(),
        }));
    }

    // Existing variant-specific clients can still query the old availability view.
    let known = |k: &Option<String>| k.as_deref().is_some_and(|k| profile.has_key(k));
    if !known(&variant) || (has_variant.is_some() && !known(&has_variant)) {
        return Err(unprocessable("Unknown variant."));
    }
    if has_variant == variant {
        return Err(unprocessable("Pick a different variant to compare with."));
    }
    let mut q = BrowseQuery::new(&media_type, variant.as_deref().unwrap_or_default());
    q.genre_id = genre;
    q.year_from = year_from.map(|y| y as i32);
    q.year_to = year_to.map(|y| y as i32);
    q.hidden_for = Some(authed.user.id);
    q.requested_only = requested_only;
    q.group_series = group == "series";
    q.page = page;
    q.page_size = page_size;
    q.has_variant = has_variant;
    q.exclude_removed = true;
    let result = browse(&mut db, &q).await?;
    Ok(Json(SuggestionsOut {
        total: result.total,
        page: result.page,
        page_size: result.page_size,
        has_more: result.has_more,
        items: result.items.into_iter().map(SuggestionOut::from).collect(),
        readiness_available: None,
    }))
}

// ---------------------------------------------------------------- hides

/// A displayed work: a movie, or one season.
struct Hide {
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i64>,
    variant_key: Option<String>,
}

impl Hide {
    /// An empty key stands for the whole unit and cannot be a claim variant.
    fn stored_variant(&self) -> &str {
        self.variant_key.as_deref().unwrap_or("")
    }
}

/// `HideIn`, with its model validator.
fn hide_in(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<Hide> {
    let obj = pyval::model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let media_type = pyval::required(&mut own, loc, obj, "media_type")
        .and_then(|v| pyval::literal(&mut own, &at(loc, "media_type"), v, &["movie", "tv"]));
    let tmdb_id = pyval::required(&mut own, loc, obj, "tmdb_id")
        .and_then(|v| pyval::int(&mut own, &at(loc, "tmdb_id"), v, Some(1), None));
    let season_number = match obj.get("season_number") {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::int(&mut own, &at(loc, "season_number"), v, Some(0), Some(i64::from(MAX_SEASON))).map(Some),
    };
    let variant_key = match obj.get("variant_key") {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::string(&mut own, &at(loc, "variant_key"), v, 1, Some(255)).map(Some),
    };
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let hide = Hide { media_type: media_type?, tmdb_id: tmdb_id?, season_number: season_number?, variant_key: variant_key? };
    if hide.season_number.is_none() != (hide.media_type == "movie") {
        pyval::value_error(errors, loc, "Movies must omit the season. TV suggestions require a season.");
        return None;
    }
    Some(hide)
}

/// `HideIn | list[HideIn]`: one work, or a series card's seasons. pydantic
/// reports both branches' errors when neither fits.
fn hide_work(body: &Bytes) -> ApiResult<Vec<Hide>> {
    let value = json_body(body)?;
    if value.is_null() {
        return Err(ValidationErrors::default().field(&["body"], "missing", "Field required").into_error());
    }
    let mut one_errors = ValidationErrors::default();
    let one_loc = pyval::loc(&["body", "function-after[validate_season(), HideIn]"]);
    if let Some(hide) = hide_in(&mut one_errors, &one_loc, &value) {
        return Ok(vec![hide]);
    }
    let mut list_errors = ValidationErrors::default();
    let list_loc = pyval::loc(&["body", "list[function-after[validate_season(), HideIn]]"]);
    let max = usize::try_from(MAX_SEASON).unwrap_or(usize::MAX);
    if let Some(list) = pyval::list(&mut list_errors, &list_loc, &value, 1, Some(max), hide_in) {
        return Ok(list);
    }
    one_errors.extend(list_errors);
    Err(one_errors.into_error())
}

/// Hide the displayed work in one transaction, including every season on a
/// series card.
async fn hide(State(state): State<AppState>, CurrentUser(authed): CurrentUser, body: Bytes) -> ApiResult<StatusCode> {
    let work = hide_work(&body)?;
    let user_id = authed.user.id;
    let mut tx = state.pool.begin().await?;
    // Serialize quota checks for this member and allow idempotent replays.
    sqlx::query("SELECT id FROM app_user WHERE id = $1 FOR KEY SHARE").bind(user_id).execute(&mut *tx).await?;
    let mut insert: QueryBuilder<Postgres> =
        QueryBuilder::new("INSERT INTO hidden_suggestion (media_type, tmdb_id, season_number, variant_key, user_id) ");
    insert.push_values(&work, |mut row, w| {
        row.push_bind(&w.media_type)
            .push_bind(w.tmdb_id)
            .push_bind(w.season_number.map(|s| s as i32))
            .push_bind(w.stored_variant())
            .push_bind(user_id);
    });
    insert.push(" ON CONFLICT DO NOTHING RETURNING id");
    let added: Vec<i64> = insert.build_query_scalar().fetch_all(&mut *tx).await?;
    if !added.is_empty() {
        let count: i64 = sqlx::query_scalar("SELECT count(*) FROM hidden_suggestion WHERE user_id = $1")
            .bind(user_id)
            .fetch_one(&mut *tx)
            .await?;
        if count > MAX_HIDDEN_PER_MEMBER {
            return Err(ApiError::new(
                StatusCode::CONFLICT,
                "You can hide up to 10,000 suggestions. Unhide some first.",
            ));
        }
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// Undo a hide.
async fn unhide(State(state): State<AppState>, CurrentUser(authed): CurrentUser, body: Bytes) -> ApiResult<StatusCode> {
    let work = hide_work(&body)?;
    let mut delete: QueryBuilder<Postgres> = QueryBuilder::new(
        "DELETE FROM hidden_suggestion WHERE user_id = ",
    );
    delete.push_bind(authed.user.id);
    delete.push(" AND (media_type, tmdb_id, coalesce(season_number, -1), variant_key) IN (");
    let mut values = delete.separated(", ");
    for w in &work {
        values.push("(");
        values.push_bind_unseparated(&w.media_type);
        values.push_unseparated(", ");
        values.push_bind_unseparated(w.tmdb_id);
        values.push_unseparated(", ");
        values.push_bind_unseparated(w.season_number.map_or(-1, |s| s as i32));
        values.push_unseparated(", ");
        values.push_bind_unseparated(w.stored_variant());
        values.push_unseparated(")");
    }
    delete.push(")");
    delete.build().execute(&state.pool).await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Serialize, sqlx::FromRow)]
struct HiddenOut {
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: Option<String>,
    title: Option<String>,
}

async fn hidden(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<Vec<HiddenOut>>> {
    let rows = sqlx::query_as(
        "SELECT h.media_type, h.tmdb_id, h.season_number, nullif(h.variant_key, '') AS variant_key, t.title \
         FROM hidden_suggestion h \
         LEFT JOIN catalog_title t ON t.media_type = h.media_type AND t.tmdb_id = h.tmdb_id \
         WHERE h.user_id = $1 ORDER BY h.created_at DESC, h.id DESC",
    )
    .bind(authed.user.id)
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(rows))
}
