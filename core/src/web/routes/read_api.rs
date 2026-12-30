//! Read API v1 (the Python core's `enc0re.web.routes.read_api` and
//! `read_api_write`, docs/reference/contracts/read-api.md): members' own tools,
//! with a personal API token.
//!
//! Only `Authorization: Bearer pt_…` is accepted here, never the session
//! cookie, and these tokens are accepted nowhere else. Reading needs any token;
//! changing something needs a write-scope token. No cookie, so no CSRF check.
//! The response shapes are this contract's, separate from the browser API's.
//! Errors are `{"detail": {"code", "message"}}`; the browser routes' plain
//! messages are given a code (`v1_error`).

use std::collections::{BTreeMap, HashMap, HashSet};

use axum::body::Bytes;
use axum::extract::{FromRequestParts, RawPathParams, RawQuery, Request, State};
use axum::http::header::{AUTHORIZATION, CONTENT_TYPE, RETRY_AFTER, WWW_AUTHENTICATE};
use axum::http::request::Parts;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, post};
use axum::{Json, Router};
use chrono::{DateTime, NaiveDate, Utc};
use serde::Serialize;
use serde_json::{json, Value};
use sqlx::{FromRow, PgConnection};

use super::checklists::{self as lists_routes, Need, RowIds, Visible};
use super::claims::{self as claims_routes, ClaimOut as BrowserClaim};
use super::contribution::PathId;
use super::tool_files as file_routes;
use crate::auth::tokens::find_token;
use crate::catalog::browse::series_seasons;
use crate::checklists::{MAX_DESCRIPTION, MAX_ITEMS, MAX_NOTE, MAX_TITLE, export_tasks, one_line};
use crate::claiming::{self, Claim, MAX_NOTES, MAX_PUBLIC_LABEL, MAX_SEASON, NewClaim, Work};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::matching::decide::{Facts, REASONS, decide};
use crate::models::User;
use crate::releases::{ReleaseFilter, counts_sql, list_releases};
use crate::time::Ts;
use crate::tracker_requests::{RequestFilter, list_requests};
use crate::variants::{KeyPart, current_profile};
use crate::web::AppState;
use crate::web::client::client_address;
use crate::web::extract::{check_range, query_int};
use crate::web::pyval::{self, Loc, at, json_error, loc, py_strip};
use crate::web::session::two_factor_setup_required;
use crate::{blocks, contribution, labels, settings, tool_files};

const MAX_PAGE_SIZE: i64 = 100;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/api/v1/me", get(me))
        .route("/api/v1/claims", get(my_claims).post(create_claim))
        .route("/api/v1/claims/check", get(check_claim))
        .route("/api/v1/claims/{claim_id}/cancel", post(cancel))
        .route("/api/v1/claims/{claim_id}/renew", post(renew))
        .route("/api/v1/titles/{media_type}/{tmdb_id}", get(title))
        .route("/api/v1/releases", get(releases))
        .route("/api/v1/tools", get(tools))
        .route("/api/v1/plugins.json", get(plugins))
        .route("/api/v1/files/{file_id}/{name}", get(file))
        .route("/api/v1/releases/check", get(check_release))
        .route("/api/v1/requests", get(requests))
        .route("/api/v1/lists", get(lists).post(create_list))
        .route("/api/v1/lists/{list_id}", get(get_list).patch(edit_list))
        .route("/api/v1/lists/{list_id}/items", post(add_items))
        .route("/api/v1/lists/{list_id}/items/{item_id}", patch(edit_item).delete(delete_item))
        .route("/api/v1/lists/{list_id}/export", get(export_list))
        .method_not_allowed_fallback(method_not_allowed)
}

async fn method_not_allowed() -> Response {
    (StatusCode::METHOD_NOT_ALLOWED, Json(json!({"detail": "Method Not Allowed"}))).into_response()
}

fn error(status: StatusCode, code: &str, message: impl Into<String>) -> ApiError {
    ApiError::coded(status, code, message)
}

/// Browser routes answer plain-text details; this contract's errors carry a code.
fn v1_error(e: ApiError) -> ApiError {
    let Value::String(message) = &e.detail else { return e };
    let code = match e.status.as_u16() {
        403 => "forbidden",
        404 => "not_found",
        409 => "conflict",
        422 => "invalid",
        _ => "error",
    };
    ApiError { detail: json!({"code": code, "message": message}), ..e }
}

// ---------------------------------------------------------------- authentication

/// The bearer value and the client's address. Checked by `read` or `write`
/// inside the handler, so a body that isn't JSON is refused first, as FastAPI
/// decodes the body before it runs any dependency.
struct Bearer {
    header: String,
    address: String,
}

impl FromRequestParts<AppState> for Bearer {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let header = parts.headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).unwrap_or("").to_owned();
        Ok(Bearer { header, address: client_address(parts, &state.config.forwarded_allow_ips) })
    }
}

impl Bearer {
    /// The token's member, for any token.
    async fn read(&self, state: &AppState) -> ApiResult<User> {
        Ok(self.token(state).await?.0)
    }

    /// The token's member, for a write-scope token.
    async fn write(&self, state: &AppState) -> ApiResult<User> {
        let (user, scope) = self.token(state).await?;
        if scope != "write" {
            return Err(error(
                StatusCode::FORBIDDEN,
                "write_scope_required",
                "This token is read-only: create a token with write access on your Account page.",
            ));
        }
        Ok(user)
    }

    async fn token(&self, state: &AppState) -> ApiResult<(User, String)> {
        let (scheme, value) = self.header.split_once(' ').unwrap_or((&self.header, ""));
        let value = py_strip(value);
        if !scheme.eq_ignore_ascii_case("bearer") || value.is_empty() {
            return Err(error(
                StatusCode::UNAUTHORIZED,
                "token_required",
                "Send a personal API token: Authorization: Bearer pt_…",
            )
            .with_header(WWW_AUTHENTICATE, "Bearer"));
        }
        // Wrong tokens count toward the same per-address limit as failed
        // logins. A valid token doesn't clear the count: that would let one
        // member's token reset the limit for password guessing.
        let limiter = &state.login_limiter;
        if let Some(wait) = limiter.retry_after(&self.address) {
            let minutes = wait.div_ceil(60);
            let s = if minutes == 1 { "" } else { "s" };
            return Err(error(
                StatusCode::TOO_MANY_REQUESTS,
                "rate_limited",
                format!("Too many failed attempts. Try again in {minutes} minute{s}."),
            )
            .with_header(RETRY_AFTER, &wait.to_string()));
        }
        let mut db = state.pool.acquire().await?;
        let Some((token, user)) = find_token(&mut db, value).await? else {
            limiter.fail(&self.address);
            return Err(error(
                StatusCode::UNAUTHORIZED,
                "invalid_token",
                "This API token is invalid or revoked, or its member is deactivated.",
            )
            .with_header(WWW_AUTHENTICATE, "Bearer error=\"invalid_token\""));
        };
        if two_factor_setup_required(&mut *db, &user).await? {
            return Err(error(
                StatusCode::FORBIDDEN,
                "two_factor_setup_required",
                "The group requires two-factor login: set it up on your Account page.",
            ));
        }
        Ok((user, token.scope))
    }
}

/// The body as JSON, before authentication: an empty body is reported as
/// missing later, with the other validation errors.
fn early_json(body: &Bytes) -> ApiResult<Option<Value>> {
    if body.is_empty() {
        return Ok(None);
    }
    serde_json::from_slice(body).map(Some).map_err(|_| json_error(body))
}

/// The body's fields, or why there are none.
fn body_fields<'a>(errors: &mut ValidationErrors, body: &'a Option<Value>) -> Option<&'a serde_json::Map<String, Value>> {
    match body {
        None => {
            errors.push(&["body"], "missing", "Field required");
            None
        }
        Some(value) => pyval::model(errors, &loc(&["body"]), value),
    }
}

// ---------------------------------------------------------------- query values

type Pairs = Vec<(String, String)>;

fn query_pairs(raw: Option<String>) -> Pairs {
    url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect()
}

fn one(pairs: &Pairs, name: &str) -> Option<String> {
    pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone())
}

fn query_literal(errors: &mut ValidationErrors, name: &str, value: Option<&str>, allowed: &[&str]) {
    if let Some(v) = value {
        pyval::literal(errors, &loc(&["query", name]), &Value::String(v.to_owned()), allowed);
    }
}

fn query_max_len(errors: &mut ValidationErrors, name: &str, value: Option<&str>, max: usize) {
    if value.is_some_and(|v| v.chars().count() > max) {
        errors.push(&["query", name], "string_too_long", format!("String should have at most {max} characters"));
    }
}

fn paging(errors: &mut ValidationErrors, pairs: &Pairs) -> (i64, i64) {
    let page = query_int(errors, "page", one(pairs, "page").as_deref());
    check_range(errors, "page", page, 1, 100_000);
    let page_size = query_int(errors, "page_size", one(pairs, "page_size").as_deref());
    check_range(errors, "page_size", page_size, 1, MAX_PAGE_SIZE);
    (page.unwrap_or(1), page_size.unwrap_or(50))
}

#[derive(Serialize)]
struct Page<T> {
    total: i64,
    page: i64,
    page_size: i64,
    items: Vec<T>,
}

// ---------------------------------------------------------------- /me

#[derive(Serialize)]
struct GroupOut {
    name: String,
}

#[derive(Serialize)]
struct ContributionOut {
    active_points: f64,
    all_time_points: f64,
    status: &'static str,
}

#[derive(Serialize)]
struct LabelOut {
    name: String,
    color: String,
    icon: Option<String>,
}

#[derive(Serialize)]
struct MeOut {
    id: i64,
    username: String,
    role: &'static str,
    account_role: &'static str,
    member_since: Ts,
    group: GroupOut,
    /// Null while the group doesn't track contribution.
    contribution: Option<ContributionOut>,
    /// The member's labels that members can see, in display order.
    labels: Vec<LabelOut>,
}

/// The token's member. 200 means an active member; 401 means not (any more).
async fn me(State(state): State<AppState>, bearer: Bearer) -> ApiResult<Json<MeOut>> {
    let user = bearer.read(&state).await?;
    let mut db = state.pool.acquire().await?;
    let contribution = if contribution::enabled(&mut db).await? {
        contribution::summaries(&mut db, Some(user.id), Ts::now()).await?.into_iter().next().map(|s| ContributionOut {
            active_points: s.active,
            all_time_points: s.all_time,
            status: s.status,
        })
    } else {
        None
    };
    // Visible labels only, even for managers: a token is for the member's own tools.
    let labels = labels::member_labels(&mut db, user.id, false)
        .await?
        .into_iter()
        .map(|l| LabelOut { name: l.name, color: l.color, icon: l.icon })
        .collect();
    Ok(Json(MeOut {
        id: user.id,
        role: if user.is_staff() { "manager" } else { "member" },
        account_role: user.role.as_str(),
        member_since: user.created_at,
        group: GroupOut { name: settings::get_str(&mut *db, "group.name").await? },
        username: user.username,
        contribution,
        labels,
    }))
}

// ---------------------------------------------------------------- /claims

#[derive(Serialize)]
struct CompletionOut {
    mode: String,
    release_name: Option<String>,
    source: Option<String>,
    published_at: Option<Ts>,
    url: Option<String>,
}

#[derive(Serialize)]
struct ClaimOut {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
    variant_label: String,
    title: String,
    state: String,
    created_at: Ts,
    renewed_at: Option<Ts>,
    expires_at: Option<Ts>,
    closed_at: Option<Ts>,
    close_reason: Option<String>,
    completion: Option<CompletionOut>,
    /// Free text every member sees (read API 1.4).
    public_label: Option<String>,
    /// Only with `include=attributes` (read API 1.2); left out otherwise.
    #[serde(skip_serializing_if = "Option::is_none")]
    attributes: Option<Vec<KeyPart>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    qualifiers: Option<Vec<KeyPart>>,
}

impl From<BrowserClaim> for ClaimOut {
    fn from(c: BrowserClaim) -> Self {
        ClaimOut {
            id: c.id,
            media_type: c.media_type,
            tmdb_id: c.tmdb_id,
            season_number: c.season_number,
            variant_key: c.variant_key,
            variant_label: c.variant_label,
            title: c.title,
            state: c.state,
            created_at: c.created_at,
            renewed_at: c.renewed_at,
            expires_at: c.expires_at,
            closed_at: c.closed_at,
            close_reason: c.close_reason,
            completion: c.completion.map(|x| CompletionOut {
                mode: x.mode,
                release_name: x.release_name,
                source: x.source,
                published_at: x.published_at,
                url: x.url,
            }),
            public_label: c.public_label,
            attributes: None,
            qualifiers: None,
        }
    }
}

const STATES: [&str; 4] = ["active", "completed", "canceled", "expired"];

/// The token owner's claims in every state (or one), newest first.
async fn my_claims(State(state): State<AppState>, bearer: Bearer, RawQuery(raw): RawQuery) -> ApiResult<Json<Page<ClaimOut>>> {
    let user = bearer.read(&state).await?;
    let pairs = query_pairs(raw);
    let mut errors = ValidationErrors::default();
    let state_filter = one(&pairs, "state");
    query_literal(&mut errors, "state", state_filter.as_deref(), &STATES);
    let mut attributes = false;
    for (i, (_, v)) in pairs.iter().filter(|(k, _)| k == "include").enumerate() {
        let found = pyval::literal(&mut errors, &at(&loc(&["query", "include"]), i), &Value::String(v.clone()), &["attributes"]);
        attributes |= found.is_some();
    }
    let (page, page_size) = paging(&mut errors, &pairs);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM claim WHERE member_id = $1 AND ($2::text IS NULL OR state = $2)")
        .bind(user.id)
        .bind(&state_filter)
        .fetch_one(&mut *db)
        .await?;
    let rows: Vec<Claim> = sqlx::query_as(&format!(
        "SELECT {} FROM claim WHERE member_id = $1 AND ($2::text IS NULL OR state = $2) \
         ORDER BY created_at DESC, id DESC LIMIT $3 OFFSET $4",
        claiming::CLAIM_COLUMNS
    ))
    .bind(user.id)
    .bind(&state_filter)
    .bind(page_size)
    .bind((page - 1) * page_size)
    .fetch_all(&mut *db)
    .await?;
    let mut items: Vec<ClaimOut> =
        claims_routes::claims_out(&mut db, &rows, None).await?.into_iter().map(ClaimOut::from).collect();
    if attributes {
        let profile = current_profile(&mut db).await?;
        for item in &mut items {
            let (attributes, qualifiers) = profile.describe(&item.variant_key);
            item.attributes = Some(attributes);
            item.qualifiers = Some(qualifiers);
        }
    }
    Ok(Json(Page { total, page, page_size, items }))
}

/// What POST /claims would decide for this work, without claiming it.
#[derive(Serialize)]
struct EligibilityOut {
    title: String,
    variant_label: String,
    owner: Option<String>,
    active_claims: i64,
    claim_limit: Option<i64>,
    blocked: Option<Value>,
    blocked_message: Option<Value>,
    needs_confirmation: bool,
    existing_release_rule: String,
    listed_seasons: Option<Vec<i32>>,
    season_listed: bool,
    unlisted_message: Option<String>,
}

/// Whether the member could claim this work now. `qualifier` repeats, `key=value` each.
async fn check_claim(State(state): State<AppState>, bearer: Bearer, RawQuery(raw): RawQuery) -> ApiResult<Json<EligibilityOut>> {
    let user = bearer.read(&state).await?;
    let e = claims_routes::eligibility(&state, &user, raw).await?;
    Ok(Json(EligibilityOut {
        title: e.title,
        variant_label: e.variant_label,
        owner: e.owner,
        active_claims: e.active_claims,
        claim_limit: e.claim_limit,
        blocked: e.blocked,
        blocked_message: e.blocked_message,
        needs_confirmation: e.needs_confirmation,
        existing_release_rule: e.existing_release_rule,
        listed_seasons: e.listed_seasons,
        season_listed: e.season_listed,
        unlisted_message: e.unlisted_message,
    }))
}

/// What a release of this name would mean to the group. `problem` says why it
/// is no work the group claims, with a reason code of release matching; the
/// fields after it are then empty.
#[derive(Serialize)]
struct ReleaseCheckOut {
    media_type: String,
    tmdb_id: i64,
    title: Option<String>,
    problem: Option<&'static str>,
    problem_message: Option<String>,
    season_number: Option<i32>,
    variant_key: Option<String>,
    variant_label: Option<String>,
    claim: Option<CheckedClaimOut>,
    releases: i64,
    /// Whether the token's member could claim it now, as `GET /claims/check` says it.
    blocked: Option<Value>,
    blocked_message: Option<Value>,
    needs_confirmation: bool,
    unlisted_message: Option<String>,
}

#[derive(Serialize, FromRow)]
struct CheckedClaimOut {
    id: i64,
    member: String,
    /// The token's member has it.
    mine: bool,
    created_at: Ts,
    expires_at: Option<Ts>,
    public_label: Option<String>,
}

/// Read a release name as release matching does, and say who has claimed that
/// work. Nothing is recorded.
async fn check_release(State(state): State<AppState>, bearer: Bearer, RawQuery(raw): RawQuery) -> ApiResult<Json<ReleaseCheckOut>> {
    let user = bearer.read(&state).await?;
    let pairs = query_pairs(raw);
    let mut errors = ValidationErrors::default();
    let (name, media_type) = (one(&pairs, "name"), one(&pairs, "media_type"));
    for (field, value) in [("name", &name), ("media_type", &media_type), ("tmdb_id", &one(&pairs, "tmdb_id"))] {
        if value.is_none() {
            errors.push(&["query", field], "missing", "Field required");
        }
    }
    query_max_len(&mut errors, "name", name.as_deref(), 512);
    query_literal(&mut errors, "media_type", media_type.as_deref(), &["movie", "tv"]);
    let tmdb_id = query_int(&mut errors, "tmdb_id", one(&pairs, "tmdb_id").as_deref());
    check_range(&mut errors, "tmdb_id", tmdb_id, 1, i64::MAX);
    errors.finish()?;
    let (name, media_type, tmdb_id) = (name.unwrap_or_default(), media_type.unwrap_or_default(), tmdb_id.unwrap_or_default());

    let mut db = state.pool.acquire().await?;
    let profile = current_profile(&mut db).await?;
    let facts = Facts {
        sighting_id: None,
        raw_name: name,
        published_at: Utc::now(),
        evidence: json!({}),
        external_ids: json!({"tmdb": {"media_type": media_type, "id": tmdb_id}}),
        mode: "trusted".into(),
        resolved: None,
    };
    let decision = decide(&mut db, &facts, &profile).await?;
    let mut out = ReleaseCheckOut {
        media_type: media_type.clone(),
        tmdb_id,
        title: decision.title.clone(),
        problem: None,
        problem_message: None,
        season_number: None,
        variant_key: None,
        variant_label: None,
        claim: None,
        releases: 0,
        blocked: None,
        blocked_message: None,
        needs_confirmation: false,
        unlisted_message: None,
    };
    let Some(unit) = decision.unit else {
        let text = REASONS.iter().find(|(code, _)| *code == decision.reason).map_or("", |(_, text)| text);
        out.problem = Some(decision.reason);
        out.problem_message = Some(decision.detail.map_or_else(|| text.to_owned(), |detail| format!("{text} {detail}")));
        return Ok(Json(out));
    };
    let work = Work { media_type, tmdb_id, season_number: unit.season_number, variant_key: unit.variant_key };
    out.claim = sqlx::query_as(
        "SELECT c.id, u.username AS member, c.member_id = $5 AS mine, c.created_at, c.expires_at, c.public_label \
         FROM claim c JOIN app_user u ON u.id = c.member_id \
         WHERE c.state = 'active' AND c.media_type = $1 AND c.tmdb_id = $2 \
           AND c.season_number IS NOT DISTINCT FROM $3 AND c.variant_key = $4",
    )
    .bind(&work.media_type)
    .bind(work.tmdb_id)
    .bind(work.season_number)
    .bind(&work.variant_key)
    .bind(user.id)
    .fetch_optional(&mut *db)
    .await?;
    out.season_number = work.season_number;
    out.variant_label = Some(profile.label_or_key(&work.variant_key));
    match claiming::check_work(&mut db, user.id, &work).await {
        Ok(elig) => {
            let blocked = elig.blocked_reason();
            out.title = Some(elig.title.clone());
            out.releases = elig.releases.len() as i64;
            out.blocked = blocked.as_ref().map(|b| b.detail["code"].clone());
            out.blocked_message = blocked.as_ref().map(|b| b.detail["message"].clone());
            out.needs_confirmation = elig.needs_confirmation();
            out.unlisted_message = elig.unlisted_message(work.season_number);
        }
        // Such as a title that is not in the catalog: it can't be claimed.
        Err(e) if e.status.is_client_error() => {
            out.blocked = Some(e.detail["code"].clone());
            out.blocked_message = Some(e.detail["message"].clone());
        }
        Err(e) => return Err(e),
    }
    out.variant_key = Some(work.variant_key);
    Ok(Json(out))
}

/// An optional field: None when left out or null.
fn optional<'a>(obj: &'a serde_json::Map<String, Value>, name: &str) -> Option<&'a Value> {
    obj.get(name).filter(|v| !v.is_null())
}

/// `dict[str, str | None]` with at most `max` items. As pydantic-core: the
/// valid items are counted, and passing `max` is the only error then.
fn qualifier_map(errors: &mut ValidationErrors, loc: &Loc, value: &Value, max: usize) -> Option<BTreeMap<String, Option<String>>> {
    let Value::Object(map) = value else {
        errors.push_at(loc.clone(), "dict_type", "Input should be a valid dictionary");
        return None;
    };
    let mut out = BTreeMap::new();
    let mut own = ValidationErrors::default();
    for (k, v) in map {
        match v {
            Value::Null => {
                out.insert(k.clone(), None);
            }
            Value::String(s) => {
                out.insert(k.clone(), Some(s.clone()));
            }
            _ => own.push_at(at(loc, k.as_str()), "string_type", "Input should be a valid string"),
        }
        if out.len() > max {
            errors.push_at(
                loc.clone(),
                "too_long",
                format!("Dictionary should have at most {max} items after validation, not more"),
            );
            return None;
        }
    }
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    Some(out)
}

struct ClaimIn {
    work: Work,
    qualifiers: BTreeMap<String, Option<String>>,
    confirm: bool,
    confirm_unlisted: bool,
    notes: Option<String>,
    public_label: Option<String>,
}

fn claim_in(errors: &mut ValidationErrors, body: &Option<Value>) -> Option<ClaimIn> {
    let obj = body_fields(errors, body)?;
    let base = loc(&["body"]);
    let media_type = pyval::required(errors, &base, obj, "media_type")
        .and_then(|v| pyval::literal(errors, &at(&base, "media_type"), v, &["movie", "tv"]));
    let tmdb_id =
        pyval::required(errors, &base, obj, "tmdb_id").and_then(|v| pyval::int(errors, &at(&base, "tmdb_id"), v, Some(1), None));
    let season_number = match optional(obj, "season_number") {
        None => Some(None),
        Some(v) => pyval::int(errors, &at(&base, "season_number"), v, Some(0), Some(i64::from(MAX_SEASON))).map(Some),
    };
    let variant_key = pyval::required(errors, &base, obj, "variant_key")
        .and_then(|v| pyval::string(errors, &at(&base, "variant_key"), v, 1, Some(255)));
    let qualifiers = match obj.get("qualifiers") {
        None => Some(BTreeMap::new()),
        Some(v) => qualifier_map(errors, &at(&base, "qualifiers"), v, 8),
    };
    let flag = |errors: &mut ValidationErrors, name: &str| match obj.get(name) {
        None => Some(false),
        Some(v) => pyval::boolean(errors, &at(&base, name), v),
    };
    let confirm = flag(errors, "confirm");
    let confirm_unlisted = flag(errors, "confirm_unlisted");
    let notes = match optional(obj, "notes") {
        None => Some(None),
        Some(v) => pyval::string(errors, &at(&base, "notes"), v, 0, Some(MAX_NOTES)).map(Some),
    };
    let public_label = match optional(obj, "public_label") {
        None => Some(None),
        Some(v) => pyval::string(errors, &at(&base, "public_label"), v, 0, Some(MAX_PUBLIC_LABEL)).map(Some),
    };
    Some(ClaimIn {
        work: Work {
            media_type: media_type?,
            tmdb_id: tmdb_id?,
            season_number: season_number?.map(|s| s as i32),
            variant_key: variant_key?,
        },
        qualifiers: qualifiers?,
        confirm: confirm?,
        confirm_unlisted: confirm_unlisted?,
        notes: notes?,
        public_label: public_label?,
    })
}

async fn create_claim(State(state): State<AppState>, bearer: Bearer, body: Bytes) -> ApiResult<Response> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let parsed = claim_in(&mut errors, &body);
    errors.finish()?;
    let Some(mut c) = parsed else { unreachable!("a valid body is a claim") };
    c.work.variant_key = claims_routes::full_key(&c.work.variant_key, &c.qualifiers)?;
    let mut tx = state.pool.begin().await?;
    let opts = NewClaim {
        confirm: c.confirm,
        confirm_unlisted: c.confirm_unlisted,
        notes: c.notes.as_deref(),
        public_label: c.public_label.as_deref(),
    };
    let created = claiming::create_claim(&mut tx, &user, &c.work, opts).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    let out = ClaimOut::from(claims_routes::claim_out(&mut db, &created, &user).await?);
    Ok((StatusCode::CREATED, Json(out)).into_response())
}

/// A token touches only its member's claims, even when the member is a manager.
async fn own_claim(db: &mut PgConnection, user: &User, claim_id: i64) -> ApiResult<()> {
    let found: Option<i64> =
        sqlx::query_scalar("SELECT member_id FROM claim WHERE id = $1").bind(claim_id).fetch_optional(db).await?;
    if found != Some(user.id) {
        return Err(error(StatusCode::NOT_FOUND, "not_found", "No such claim."));
    }
    Ok(())
}

async fn cancel(State(state): State<AppState>, bearer: Bearer, ids: RowIds, body: Bytes) -> ApiResult<Json<ClaimOut>> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let reason = body_fields(&mut errors, &body).and_then(|obj| match optional(obj, "reason") {
        None => Some(None),
        Some(v) => pyval::string(&mut errors, &loc(&["body", "reason"]), v, 0, Some(500)).map(Some),
    });
    let claim_id = lists_routes::path_then_body(ids, errors)?[0];
    let reason = reason.flatten();
    let mut tx = state.pool.begin().await?;
    own_claim(&mut tx, &user, claim_id).await?;
    let canceled = claiming::cancel_claim(&mut tx, claim_id, &user, reason.as_deref()).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claims_routes::claim_out(&mut db, &canceled, &user).await?.into()))
}

async fn renew(State(state): State<AppState>, bearer: Bearer, ids: RowIds) -> ApiResult<Json<ClaimOut>> {
    let user = bearer.write(&state).await?;
    let claim_id = ids.finish()?[0];
    let mut tx = state.pool.begin().await?;
    own_claim(&mut tx, &user, claim_id).await?;
    let renewed = claiming::renew_claim(&mut tx, claim_id, &user).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(claims_routes::claim_out(&mut db, &renewed, &user).await?.into()))
}

// ---------------------------------------------------------------- /titles

#[derive(Serialize)]
struct SeasonOut {
    season_number: i32,
    name: Option<String>,
    episode_count: Option<i32>,
    air_date: Option<NaiveDate>,
    listed: bool,
}

#[derive(Serialize, Clone)]
struct VariantOut {
    key: String,
    label: String,
}

#[derive(Serialize, Clone)]
struct ActiveClaimOut {
    id: i64,
    member: String,
    created_at: Ts,
    expires_at: Option<Ts>,
    public_label: Option<String>,
}

/// One claimable unit: a movie or a season, in one variant.
#[derive(Serialize)]
struct WorkOut {
    season_number: Option<i32>,
    variant_key: String,
    /// Like Browse: released wins over claimed.
    state: &'static str,
    released: bool,
    claim: Option<ActiveClaimOut>,
}

#[derive(Serialize, FromRow)]
struct TitleReleaseOut {
    id: i64,
    season_number: Option<i32>,
    variant_key: String,
    name: Option<String>,
    first_seen_at: Ts,
}

/// A manager's block on new claims; who blocked it is left out.
#[derive(Serialize)]
struct BlockOut {
    season_number: Option<i32>,
    reason: String,
    blocked_at: Ts,
}

#[derive(Serialize)]
struct TitleOut {
    media_type: String,
    tmdb_id: i64,
    title: Option<String>,
    original_title: Option<String>,
    release_date: Option<NaiveDate>,
    poster_path: Option<String>,
    imdb_id: Option<String>,
    in_catalog: bool,
    seasons: Vec<SeasonOut>,
    variants: Vec<VariantOut>,
    works: Vec<WorkOut>,
    releases: Vec<TitleReleaseOut>,
    blocks: Vec<BlockOut>,
}

#[derive(FromRow)]
struct TitleEntry {
    title: Option<String>,
    original_title: Option<String>,
    release_date: Option<NaiveDate>,
    poster_path: Option<String>,
    imdb_id: Option<String>,
}

#[derive(FromRow)]
struct TitleClaim {
    id: i64,
    season_number: Option<i32>,
    variant_key: String,
    state: String,
    title_snapshot: String,
    created_at: DateTime<Utc>,
    expires_at: Option<DateTime<Utc>>,
    public_label: Option<String>,
    member: String,
}

/// What the title page shows: seasons, and each variant's state with its active claim.
async fn title(State(state): State<AppState>, bearer: Bearer, raw: RawPathParams) -> ApiResult<Json<TitleOut>> {
    bearer.read(&state).await?;
    let params: HashMap<&str, &str> = raw.iter().collect();
    let mut errors = ValidationErrors::default();
    let media_type = params.get("media_type").copied().unwrap_or_default().to_owned();
    pyval::literal(&mut errors, &loc(&["path", "media_type"]), &Value::String(media_type.clone()), &["movie", "tv"]);
    let tmdb_id = match params.get("tmdb_id").map(|v| v.trim().parse::<i64>()) {
        Some(Ok(id)) => id,
        _ => {
            errors.push(&["path", "tmdb_id"], "int_parsing", "Input should be a valid integer, unable to parse string as an integer");
            0
        }
    };
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let entry: Option<TitleEntry> = sqlx::query_as(
        "SELECT title, original_title, release_date, poster_path, imdb_id FROM catalog_title \
         WHERE media_type = $1 AND tmdb_id = $2",
    )
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_optional(&mut *db)
    .await?;
    let claims: Vec<TitleClaim> = sqlx::query_as(
        "SELECT c.id, c.season_number, c.variant_key, c.state, c.title_snapshot, c.created_at, c.expires_at, c.public_label, \
                coalesce(u.username, '') AS member \
         FROM claim c LEFT JOIN app_user u ON u.id = c.member_id \
         WHERE c.media_type = $1 AND c.tmdb_id = $2 \
         ORDER BY c.season_number NULLS FIRST, c.created_at DESC, c.id DESC",
    )
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_all(&mut *db)
    .await?;
    // Left the catalog: fall back to the name recorded with a claim.
    let title = entry.as_ref().and_then(|e| e.title.clone()).or_else(|| claims.first().map(|c| c.title_snapshot.clone()));
    if title.is_none() {
        return Err(error(StatusCode::NOT_FOUND, "not_found", "Unknown title."));
    }
    let tv = media_type == "tv";
    let seasons = if tv { series_seasons(&mut db, tmdb_id).await? } else { Vec::new() };
    let releases: Vec<TitleReleaseOut> = sqlx::query_as(&format!(
        "SELECT r.id, r.season_number, r.variant_key, r.name, r.first_seen_at FROM release r \
         WHERE r.media_type = $1 AND r.tmdb_id = $2 AND {} \
         ORDER BY r.season_number NULLS FIRST, r.first_seen_at",
        counts_sql("r")
    ))
    .bind(&media_type)
    .bind(tmdb_id)
    .fetch_all(&mut *db)
    .await?;
    let blocks = blocks::for_title(&mut db, &media_type, tmdb_id).await?;
    let profile = current_profile(&mut db).await?;

    let released: HashSet<(Option<i32>, String)> =
        releases.iter().map(|r| (r.season_number, r.variant_key.clone())).collect();
    let mut active: HashMap<(Option<i32>, String), ActiveClaimOut> = HashMap::new();
    for c in claims.iter().filter(|c| c.state == "active") {
        active.insert(
            (c.season_number, c.variant_key.clone()),
            ActiveClaimOut {
                id: c.id,
                member: c.member.clone(),
                created_at: Ts(c.created_at),
                expires_at: c.expires_at.map(Ts),
                public_label: c.public_label.clone(),
            },
        );
    }
    let units: Vec<Option<i32>> = if tv { seasons.iter().map(|s| Some(s.season_number)).collect() } else { vec![None] };
    // Qualified variants (decision 0003) are listed only where a claim or a
    // release has one, after the base variants.
    let base = profile.keys();
    let mut qualified: Vec<String> = released
        .iter()
        .chain(active.keys())
        .map(|(_, k)| k.clone())
        .filter(|k| !base.contains(k.as_str()) && profile.claimable(k))
        .collect::<HashSet<_>>()
        .into_iter()
        .collect();
    qualified.sort_by_key(|k| profile.label_or_key(k));
    let mut variants: Vec<VariantOut> =
        profile.variants.iter().map(|v| VariantOut { key: v.key.clone(), label: v.label.clone() }).collect();
    variants.extend(qualified.iter().map(|k| VariantOut { key: k.clone(), label: profile.label_or_key(k) }));
    let mut works = Vec::new();
    for season in &units {
        for v in &variants {
            let key = (*season, v.key.clone());
            let seen = released.contains(&key) || active.contains_key(&key);
            if qualified.contains(&v.key) && !seen {
                continue;
            }
            let claim = active.get(&key).cloned();
            let is_released = released.contains(&key);
            works.push(WorkOut {
                season_number: *season,
                variant_key: v.key.clone(),
                state: if is_released {
                    "released"
                } else if claim.is_some() {
                    "claimed"
                } else {
                    "open"
                },
                released: is_released,
                claim,
            });
        }
    }
    let e = entry.as_ref();
    Ok(Json(TitleOut {
        media_type,
        tmdb_id,
        title,
        original_title: e.and_then(|e| e.original_title.clone()),
        release_date: e.and_then(|e| e.release_date),
        poster_path: e.and_then(|e| e.poster_path.clone()),
        imdb_id: e.and_then(|e| e.imdb_id.clone()),
        in_catalog: entry.is_some(),
        seasons: seasons
            .into_iter()
            .map(|s| SeasonOut {
                season_number: s.season_number,
                name: s.name,
                episode_count: s.episode_count,
                air_date: s.air_date,
                listed: s.listed,
            })
            .collect(),
        variants,
        works,
        releases,
        blocks: blocks
            .into_iter()
            .map(|b| BlockOut { season_number: b.season_number, reason: b.reason, blocked_at: b.blocked_at })
            .collect(),
    }))
}

// ---------------------------------------------------------------- /releases

#[derive(Serialize)]
struct SeenOnOut {
    source: String,
    source_label: String,
    url: Option<String>,
    published_at: Ts,
}

#[derive(Serialize)]
struct ReleaseOut {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
    variant_label: String,
    title: String,
    poster_path: Option<String>,
    name: Option<String>,
    group_tag: Option<String>,
    published_at: Option<Ts>,
    first_seen_at: Ts,
    seen_on: Vec<SeenOnOut>,
}

/// The group's recorded releases, newest first, with the sources each was seen on.
async fn releases(State(state): State<AppState>, bearer: Bearer, RawQuery(raw): RawQuery) -> ApiResult<Json<Page<ReleaseOut>>> {
    bearer.read(&state).await?;
    let pairs = query_pairs(raw);
    let f = ReleaseFilter {
        q: one(&pairs, "q"),
        media_type: one(&pairs, "media_type"),
        variant_key: one(&pairs, "variant_key"),
        seen_on: one(&pairs, "seen_on"),
        not_seen_on: one(&pairs, "not_seen_on"),
        qualifiers: Vec::new(),
    };
    let mut errors = ValidationErrors::default();
    query_max_len(&mut errors, "q", f.q.as_deref(), 100);
    query_literal(&mut errors, "media_type", f.media_type.as_deref(), &["movie", "tv"]);
    query_max_len(&mut errors, "variant_key", f.variant_key.as_deref(), 255);
    query_max_len(&mut errors, "seen_on", f.seen_on.as_deref(), 32);
    query_max_len(&mut errors, "not_seen_on", f.not_seen_on.as_deref(), 32);
    let (page, page_size) = paging(&mut errors, &pairs);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let (total, rows) = list_releases(&mut db, &f, page, page_size).await?;
    // A source's withdrawn sighting of a release that still counts elsewhere is
    // left out here; the browser's list shows it struck through.
    let items = rows
        .into_iter()
        .map(|r| ReleaseOut {
            id: r.id,
            media_type: r.media_type,
            tmdb_id: r.tmdb_id,
            season_number: r.season_number,
            variant_key: r.variant_key,
            variant_label: r.variant_label,
            title: r.title,
            poster_path: r.poster_path,
            name: r.name,
            group_tag: r.group_tag,
            published_at: r.published_at,
            first_seen_at: r.first_seen_at,
            seen_on: r
                .seen_on
                .into_iter()
                .filter(|s| !s.withdrawn)
                .map(|s| SeenOnOut { source: s.source, source_label: s.source_label, url: s.url, published_at: s.published_at })
                .collect(),
        })
        .collect();
    Ok(Json(Page { total, page, page_size, items }))
}

// ---------------------------------------------------------------- /tools

#[derive(Serialize)]
struct ToolReleaseOut {
    version: String,
    important: bool,
    created_at: Ts,
    files: Vec<ToolFileOut>,
}

#[derive(Serialize)]
struct ToolOut {
    id: i64,
    name: String,
    download_url: Option<String>,
    latest: Option<ToolReleaseOut>,
    /// Whether the member confirmed the newest release; null while
    /// acknowledgments are off. True when the tool has no release yet.
    up_to_date: Option<bool>,
}

/// A file of a release; `url` is a path on this site, for the same token.
#[derive(Serialize)]
struct ToolFileOut {
    name: String,
    size: i64,
    sha256: String,
    url: String,
}

impl From<tool_files::ToolFile> for ToolFileOut {
    fn from(f: tool_files::ToolFile) -> Self {
        let url = format!("/api/v1/files/{}/{}", f.id, tool_files::percent_encode(&f.name));
        Self { name: f.name, size: f.size, sha256: f.sha256, url }
    }
}

async fn tools_on(db: &mut PgConnection) -> ApiResult<()> {
    if !settings::get_bool(&mut *db, "tools.enabled").await? {
        return Err(error(StatusCode::NOT_FOUND, "module_disabled", "The Tools module is off."));
    }
    Ok(())
}

/// The plugins among the tools' files, as a plugin repository.
async fn plugins(State(state): State<AppState>, bearer: Bearer) -> ApiResult<Json<Value>> {
    bearer.read(&state).await?;
    let mut db = state.pool.acquire().await?;
    tools_on(&mut db).await?;
    let name = settings::get_str(&mut *db, "group.name").await?;
    Ok(Json(tool_files::repository(&mut db, &name).await?))
}

/// One file. Its name in the address is for people; the number finds it.
async fn file(State(state): State<AppState>, bearer: Bearer, PathId(id, errors): PathId, request: Request) -> ApiResult<Response> {
    bearer.read(&state).await?;
    errors.finish()?;
    tools_on(&mut *state.pool.acquire().await?).await?;
    file_routes::send(&state, id.unwrap_or_default(), request).await
}

/// The group's tools in their order, each with its newest release.
async fn tools(State(state): State<AppState>, bearer: Bearer) -> ApiResult<Json<Vec<ToolOut>>> {
    let user = bearer.read(&state).await?;
    let mut db = state.pool.acquire().await?;
    tools_on(&mut db).await?;
    let acks = settings::get_bool(&mut *db, "tools.acknowledgments").await?;
    #[derive(FromRow)]
    struct Row {
        id: i64,
        name: String,
        download_url: Option<String>,
        release_id: Option<i64>,
        version: Option<String>,
        important: Option<bool>,
        created_at: Option<Ts>,
        acked: Option<i64>,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT t.id, t.name, t.download_url, r.id AS release_id, r.version, r.important, r.created_at, \
                a.release_id AS acked \
         FROM tool t \
         LEFT JOIN LATERAL (SELECT id, version, important, created_at FROM tool_release \
                            WHERE tool_id = t.id ORDER BY id DESC LIMIT 1) r ON true \
         LEFT JOIN tool_ack a ON a.tool_id = t.id AND a.member_id = $1 \
         ORDER BY t.position, t.id",
    )
    .bind(user.id)
    .fetch_all(&mut *db)
    .await?;
    let ids: Vec<i64> = rows.iter().filter_map(|r| r.release_id).collect();
    let mut files = tool_files::of_releases(&mut db, &ids).await?;
    Ok(Json(
        rows.into_iter()
            .map(|r| {
                let latest = match (r.version, r.important, r.created_at) {
                    (Some(version), Some(important), Some(created_at)) => {
                        let files = files.remove(&r.release_id.unwrap_or_default()).unwrap_or_default();
                        Some(ToolReleaseOut { version, important, created_at, files: files.into_iter().map(ToolFileOut::from).collect() })
                    }
                    _ => None,
                };
                let up_to_date = r.release_id.is_none_or(|id| r.acked == Some(id));
                ToolOut { id: r.id, name: r.name, download_url: r.download_url, latest, up_to_date: acks.then_some(up_to_date) }
            })
            .collect(),
    ))
}

// ---------------------------------------------------------------- /requests

#[derive(Serialize)]
struct RewardOut {
    amount: f64,
    unit: String,
}

#[derive(Serialize)]
struct RequestOut {
    id: i64,
    source: String,
    source_label: String,
    name: String,
    url: Option<String>,
    requested_at: Ts,
    status: &'static str,
    fulfilled: bool,
    claimed_on_tracker: Option<bool>,
    reward: Option<RewardOut>,
    matched: bool,
    media_type: Option<String>,
    tmdb_id: Option<i64>,
    title: Option<String>,
    season_number: Option<i32>,
    episode_number: Option<i32>,
    variant_key: Option<String>,
    variant_label: Option<String>,
    claimed_by: Option<String>,
}

/// Tracker requests, open first (highest reward, then oldest). `status`
/// defaults to `open`; `all` lists every status.
async fn requests(State(state): State<AppState>, bearer: Bearer, RawQuery(raw): RawQuery) -> ApiResult<Json<Page<RequestOut>>> {
    bearer.read(&state).await?;
    let pairs = query_pairs(raw);
    let mut errors = ValidationErrors::default();
    let status = one(&pairs, "status").unwrap_or_else(|| "open".to_owned());
    query_literal(&mut errors, "status", Some(&status), &["open", "pending", "filled", "all"]);
    let media_type = one(&pairs, "media_type");
    query_literal(&mut errors, "media_type", media_type.as_deref(), &["movie", "tv"]);
    let source = one(&pairs, "source");
    query_max_len(&mut errors, "source", source.as_deref(), 32);
    let (page, page_size) = paging(&mut errors, &pairs);
    errors.finish()?;
    let f = RequestFilter {
        state: (status != "all").then_some(status),
        source,
        media_type,
        ..Default::default()
    };
    let mut db = state.pool.acquire().await?;
    let profile = current_profile(&mut db).await?;
    let (total, rows) = list_requests(&mut db, &f, page, page_size, &profile).await?;
    let items = rows
        .into_iter()
        .map(|r| RequestOut {
            reward: match (r.reward_amount.as_deref().and_then(|a| a.parse::<f64>().ok()), r.reward_unit) {
                (Some(amount), Some(unit)) if !unit.is_empty() => Some(RewardOut { amount, unit }),
                _ => None,
            },
            id: r.id,
            source: r.source,
            source_label: r.source_label,
            name: r.name,
            url: r.url,
            requested_at: r.requested_at,
            status: r.state,
            fulfilled: r.fulfilled,
            claimed_on_tracker: r.claimed_on_tracker,
            matched: r.match_status == "matched",
            media_type: r.media_type,
            tmdb_id: r.tmdb_id,
            title: r.title,
            season_number: r.season_number,
            episode_number: r.episode_number,
            variant_key: r.variant_key,
            variant_label: r.variant_label,
            claimed_by: r.claimed_by,
        })
        .collect();
    Ok(Json(Page { total, page, page_size, items }))
}

// ---------------------------------------------------------------- /lists

#[derive(Serialize, FromRow)]
struct ItemOut {
    id: i64,
    title: String,
    note: String,
    done: bool,
}

#[derive(Serialize)]
struct ListOut {
    id: i64,
    name: String,
    description: String,
    visibility: String,
    /// None when the owner's account is gone.
    owner: Option<String>,
    updated_at: Ts,
    item_count: i64,
    done_count: i64,
    can_edit: bool,
    can_manage: bool,
}

#[derive(Serialize)]
struct ListDetailOut {
    #[serde(flatten)]
    list: ListOut,
    items: Vec<ItemOut>,
}

fn list_out(v: Visible, item_count: i64, done_count: i64) -> ListOut {
    ListOut {
        id: v.id,
        name: v.name,
        description: v.description,
        visibility: v.visibility,
        owner: v.owner,
        updated_at: v.updated_at,
        item_count,
        done_count,
        can_edit: v.can_edit,
        can_manage: v.can_manage,
    }
}

/// The list as the member sees it now (after any change in this request).
async fn detail(db: &mut PgConnection, user: &User, list_id: i64) -> ApiResult<ListDetailOut> {
    let row: Option<Visible> = sqlx::query_as(&format!("{} AND c.id = $2", lists_routes::visible_sql(user)))
        .bind(user.id)
        .bind(list_id)
        .fetch_optional(&mut *db)
        .await?;
    let row = row.ok_or_else(|| error(StatusCode::NOT_FOUND, "not_found", "Checklist not found."))?;
    let items: Vec<ItemOut> =
        sqlx::query_as("SELECT id, title, note, done FROM checklist_item WHERE checklist_id = $1 ORDER BY id")
            .bind(list_id)
            .fetch_all(&mut *db)
            .await?;
    let done = items.iter().filter(|i| i.done).count() as i64;
    Ok(ListDetailOut { list: list_out(row, items.len() as i64, done), items })
}

async fn access(db: &mut PgConnection, user: &User, list_id: i64, need: Need) -> ApiResult<Visible> {
    lists_routes::access(db, user, list_id, need).await.map_err(v1_error)
}

/// The checklists the member can open (their own, shared with them, and the
/// group's), most recently changed first.
async fn lists(State(state): State<AppState>, bearer: Bearer) -> ApiResult<Json<Vec<ListOut>>> {
    let user = bearer.read(&state).await?;
    #[derive(FromRow)]
    struct Row {
        #[sqlx(flatten)]
        list: Visible,
        item_count: i64,
        done_count: i64,
    }
    let rows: Vec<Row> = sqlx::query_as(&format!(
        "SELECT v.*, (SELECT count(*) FROM checklist_item i WHERE i.checklist_id = v.id) AS item_count, \
                (SELECT count(*) FROM checklist_item i WHERE i.checklist_id = v.id AND i.done) AS done_count \
         FROM ({}) v ORDER BY v.updated_at DESC, v.id DESC",
        lists_routes::visible_sql(&user)
    ))
    .bind(user.id)
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(rows.into_iter().map(|r| list_out(r.list, r.item_count, r.done_count)).collect()))
}

async fn create_list(State(state): State<AppState>, bearer: Bearer, body: Bytes) -> ApiResult<(StatusCode, Json<ListDetailOut>)> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = body_fields(&mut errors, &body) {
        let name = pyval::required(&mut errors, &base, obj, "name")
            .and_then(|v| lists_routes::text(&mut errors, &at(&base, "name"), v, true, 1, 120));
        let description = match obj.get("description") {
            Some(v) => lists_routes::text(&mut errors, &at(&base, "description"), v, false, 0, MAX_DESCRIPTION),
            None => Some(String::new()),
        };
        let vis = match obj.get("visibility") {
            Some(v) => lists_routes::visibility(&mut errors, v),
            None => Some("private".to_owned()),
        };
        if let (Some(name), Some(description), Some(vis)) = (name, description, vis) {
            parsed = Some((name, description, vis));
        }
    }
    errors.finish()?;
    let Some((name, description, vis)) = parsed else { unreachable!("a valid body is a list") };
    let mut tx = state.pool.begin().await?;
    let id: i64 = sqlx::query_scalar(
        "INSERT INTO checklist (owner_id, name, description, visibility) VALUES ($1, $2, $3, $4) RETURNING id",
    )
    .bind(user.id)
    .bind(one_line(&name))
    .bind(py_strip(&description))
    .bind(&vis)
    .fetch_one(&mut *tx)
    .await?;
    let out = detail(&mut tx, &user, id).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(out)))
}

async fn get_list(State(state): State<AppState>, bearer: Bearer, ids: RowIds) -> ApiResult<Json<ListDetailOut>> {
    let user = bearer.read(&state).await?;
    let list_id = ids.finish()?[0];
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &user, list_id, Need::View).await?;
    let out = detail(&mut tx, &user, list_id).await?;
    tx.commit().await?;
    Ok(Json(out))
}

/// Fields left out (or null) keep their value.
async fn edit_list(State(state): State<AppState>, bearer: Bearer, ids: RowIds, body: Bytes) -> ApiResult<Json<ListDetailOut>> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = body_fields(&mut errors, &body) {
        let name = match optional(obj, "name") {
            None => Some(None),
            Some(v) => lists_routes::text(&mut errors, &at(&base, "name"), v, true, 1, 120).map(Some),
        };
        let description = match optional(obj, "description") {
            None => Some(None),
            Some(v) => lists_routes::text(&mut errors, &at(&base, "description"), v, false, 0, MAX_DESCRIPTION).map(Some),
        };
        if let (Some(name), Some(description)) = (name, description) {
            parsed = Some((name, description));
        }
    }
    let list_id = lists_routes::path_then_body(ids, errors)?[0];
    let Some((name, description)) = parsed else { unreachable!("a valid body is a patch") };
    let mut tx = state.pool.begin().await?;
    let list = access(&mut tx, &user, list_id, Need::Edit).await?;
    let name = name.unwrap_or(list.name);
    let description = description.unwrap_or(list.description);
    sqlx::query("UPDATE checklist SET name = $2, description = $3, updated_at = clock_timestamp() WHERE id = $1")
        .bind(list_id)
        .bind(one_line(name.trim()))
        .bind(py_strip(&description))
        .execute(&mut *tx)
        .await?;
    let out = detail(&mut tx, &user, list_id).await?;
    tx.commit().await?;
    Ok(Json(out))
}

struct NewItem {
    title: String,
    note: String,
    done: bool,
}

fn new_item(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<NewItem> {
    let obj = pyval::model(errors, loc, value)?;
    let title = pyval::required(errors, loc, obj, "title")
        .and_then(|v| lists_routes::text(errors, &at(loc, "title"), v, true, 1, MAX_TITLE));
    let note = match obj.get("note") {
        Some(v) => lists_routes::text(errors, &at(loc, "note"), v, true, 0, MAX_NOTE),
        None => Some(String::new()),
    };
    let done = match obj.get("done") {
        Some(v) => pyval::boolean(errors, &at(loc, "done"), v),
        None => Some(false),
    };
    Some(NewItem { title: title?, note: note?, done: done? })
}

async fn add_items(State(state): State<AppState>, bearer: Bearer, ids: RowIds, body: Bytes) -> ApiResult<(StatusCode, Json<Vec<ItemOut>>)> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let items = body_fields(&mut errors, &body).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "items").and_then(|v| {
            pyval::list(&mut errors, &at(&base, "items"), v, 1, Some(MAX_ITEMS as usize), new_item)
        })
    });
    let list_id = lists_routes::path_then_body(ids, errors)?[0];
    let Some(items) = items else { unreachable!("a valid body has items") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &user, list_id, Need::Edit).await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM checklist_item WHERE checklist_id = $1")
        .bind(list_id)
        .fetch_one(&mut *tx)
        .await?;
    if count + items.len() as i64 > MAX_ITEMS {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "invalid", format!("A checklist can hold up to {MAX_ITEMS} items.")));
    }
    // One line each, like the app's own editing.
    let mut out = Vec::with_capacity(items.len());
    for item in &items {
        let row: ItemOut = sqlx::query_as(
            "INSERT INTO checklist_item (checklist_id, title, note, done) VALUES ($1, $2, $3, $4) \
             RETURNING id, title, note, done",
        )
        .bind(list_id)
        .bind(one_line(&item.title))
        .bind(one_line(&item.note))
        .bind(item.done)
        .fetch_one(&mut *tx)
        .await?;
        out.push(row);
    }
    lists_routes::touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(out)))
}

/// Fields left out (or null) keep their value.
async fn edit_item(State(state): State<AppState>, bearer: Bearer, ids: RowIds, body: Bytes) -> ApiResult<Json<ItemOut>> {
    let body = early_json(&body)?;
    let user = bearer.write(&state).await?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut patch = None;
    if let Some(obj) = body_fields(&mut errors, &body) {
        let text = |errors: &mut ValidationErrors, name: &str, min: usize, max: usize| match optional(obj, name) {
            None => Some(None),
            Some(v) => lists_routes::text(errors, &at(&base, name), v, true, min, max).map(Some),
        };
        let title = text(&mut errors, "title", 1, MAX_TITLE);
        let note = text(&mut errors, "note", 0, MAX_NOTE);
        let done = match optional(obj, "done") {
            None => Some(None),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "done"), v).map(Some),
        };
        if let (Some(title), Some(note), Some(done)) = (title, note, done) {
            patch = Some((title, note, done));
        }
    }
    let ids = lists_routes::path_then_body(ids, errors)?;
    let (list_id, item_id) = (ids[0], ids[1]);
    let Some((title, note, done)) = patch else { unreachable!("a valid body is a patch") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &user, list_id, Need::Edit).await?;
    lists_routes::find_item(&mut tx, list_id, item_id).await.map_err(v1_error)?;
    let item: ItemOut = sqlx::query_as(
        "UPDATE checklist_item SET title = coalesce($2, title), note = coalesce($3, note), done = coalesce($4, done) \
         WHERE id = $1 RETURNING id, title, note, done",
    )
    .bind(item_id)
    .bind(title.as_deref().map(one_line))
    .bind(note.as_deref().map(one_line))
    .bind(done)
    .fetch_one(&mut *tx)
    .await?;
    lists_routes::touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(Json(item))
}

async fn delete_item(State(state): State<AppState>, bearer: Bearer, ids: RowIds) -> ApiResult<StatusCode> {
    let user = bearer.write(&state).await?;
    let ids = ids.finish()?;
    let (list_id, item_id) = (ids[0], ids[1]);
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &user, list_id, Need::Edit).await?;
    lists_routes::find_item(&mut tx, list_id, item_id).await.map_err(v1_error)?;
    sqlx::query("DELETE FROM checklist_item WHERE id = $1").bind(item_id).execute(&mut *tx).await?;
    lists_routes::touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// The list as a Markdown task list, the same file the app downloads.
async fn export_list(State(state): State<AppState>, bearer: Bearer, ids: RowIds) -> ApiResult<Response> {
    let user = bearer.read(&state).await?;
    let list_id = ids.finish()?[0];
    let mut tx = state.pool.begin().await?;
    let list = access(&mut tx, &user, list_id, Need::View).await?;
    let items: Vec<(String, String, bool)> =
        sqlx::query_as("SELECT title, note, done FROM checklist_item WHERE checklist_id = $1 ORDER BY id")
            .bind(list_id)
            .fetch_all(&mut *tx)
            .await?;
    tx.commit().await?;
    let text = export_tasks(&list.name, &list.description, &items);
    Ok(([(CONTENT_TYPE, "text/plain; charset=utf-8")], text).into_response())
}
