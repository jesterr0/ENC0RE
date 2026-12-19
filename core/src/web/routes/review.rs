//! Operator review (manager): sightings, manual completion, and event
//! deliveries (the Python core's `enc0re.web.routes.review`).

use std::collections::HashMap;

use axum::body::Bytes;
use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use super::source_jobs::time_field;
use crate::activity::{self, Target, claim_details, claim_target};
use crate::claiming::{Claim, claim_error, describe_claim, locked_claim, notify_owner, require_active};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::contract::py_value_repr;
use crate::matching::apply::process_sighting;
use crate::matching::complete::{Completion, ReleaseRef, SightingRef, complete_claim};
use crate::models::User;
use crate::releases::like;
use crate::settings;
use crate::time::Ts;
use crate::tracker_requests::reason_text;
use crate::variants::current_profile;
use crate::web::AppState;
use crate::web::extract::{PathParams, check_range, query_int};
use crate::web::session::Manager;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/sightings", get(list_sightings))
        .route("/sightings/bulk", post(bulk))
        .route("/sightings/{sighting_id}/dismiss", post(dismiss))
        .route("/sightings/{sighting_id}/rematch", post(rematch))
        .route("/sightings/{sighting_id}/confirm", post(confirm))
        .route("/sightings/{sighting_id}/resolve", post(resolve).delete(clear_resolution))
        .route("/claims/{claim_id}/complete", post(complete_manually))
        .route("/completion-requests", get(completion_requests))
        .route("/claims/{claim_id}/completion-decision", post(review_completion_request))
        .route("/consumers", get(list_consumers))
        .route("/deliveries", get(list_deliveries))
        .route("/deliveries/{delivery_id}/retry", post(retry))
}

const STATUSES: &[&str] = &["pending", "matched", "unresolved", "ignored", "dismissed"];

/// A status outside `SightingStatus | Literal["all"]`: pydantic reports each
/// member of the union.
fn status_error(errors: &mut ValidationErrors, place: &str) {
    errors.push(
        &[place, "status", "literal['pending','matched','unresolved','ignored','dismissed']"],
        "literal_error",
        "Input should be 'pending', 'matched', 'unresolved', 'ignored' or 'dismissed'",
    );
    errors.push(&[place, "status", "literal['all']"], "literal_error", "Input should be 'all'");
}
/// What a resolution says about the release; "by" and "confirms" are bookkeeping.
const RESOLUTION_KEYS: &[&str] = &["attributes", "title", "season"];

/// Python's `REASONS.get(code)` for sightings.
fn reason_label(code: &str) -> Option<&'static str> {
    reason_text(code)
}

// ---------------------------------------------------------------- body helpers

/// A JSON body as FastAPI reads a model: an object, else 422.
fn object_body(body: &Bytes) -> ApiResult<Map<String, Value>> {
    match serde_json::from_slice::<Value>(body) {
        Ok(Value::Object(map)) => Ok(map),
        Ok(_) => Err(ValidationErrors::default()
            .field(&["body"], "model_attributes_type", "Input should be a valid dictionary or object to extract fields from")
            .into_error()),
        Err(_) if body.is_empty() => {
            Err(ValidationErrors::default().field(&["body"], "missing", "Field required").into_error())
        }
        Err(_) => Err(ValidationErrors::default().field(&["body"], "json_invalid", "JSON decode error").into_error()),
    }
}

fn present<'a>(obj: &'a Map<String, Value>, name: &str) -> Option<&'a Value> {
    obj.get(name).filter(|v| !v.is_null())
}

fn opt_string(errors: &mut ValidationErrors, obj: &Map<String, Value>, name: &str, min: usize, max: usize) -> Option<String> {
    let value = present(obj, name)?;
    let loc = ["body", name];
    let Value::String(s) = value else {
        errors.push(&loc, "string_type", "Input should be a valid string");
        return None;
    };
    let n = s.chars().count();
    if n < min {
        errors.push(&loc, "string_too_short", format!("String should have at least {min} character{}", if min == 1 { "" } else { "s" }));
    } else if n > max {
        errors.push(&loc, "string_too_long", format!("String should have at most {max} characters"));
    } else {
        return Some(s.clone());
    }
    None
}

fn opt_int(errors: &mut ValidationErrors, obj: &Map<String, Value>, name: &str, min: Option<i64>, max: Option<i64>) -> Option<i64> {
    let value = present(obj, name)?;
    let loc = ["body", name];
    let n = match value {
        Value::Number(n) if n.is_i64() => n.as_i64(),
        Value::Number(n) => n.as_f64().filter(|f| f.fract() == 0.0).map(|f| f as i64),
        Value::String(s) => s.trim().parse::<i64>().ok(),
        _ => None,
    };
    let Some(n) = n else {
        errors.push(&loc, "int_parsing", "Input should be a valid integer");
        return None;
    };
    if let Some(min) = min.filter(|m| n < *m) {
        errors.push(&loc, "greater_than_equal", format!("Input should be greater than or equal to {min}"));
        return None;
    }
    if let Some(max) = max.filter(|m| n > *m) {
        errors.push(&loc, "less_than_equal", format!("Input should be less than or equal to {max}"));
        return None;
    }
    Some(n)
}

fn required_time(errors: &mut ValidationErrors, obj: &Map<String, Value>, name: &str) -> Option<DateTime<Utc>> {
    match obj.get(name) {
        None => {
            errors.push(&["body", name], "missing", "Field required");
            None
        }
        Some(v) => time_field(errors, &["body", name], v).map(|t| t.with_timezone(&Utc)),
    }
}

/// `dict[str, str | None]` with at most 16 items.
fn attributes(errors: &mut ValidationErrors, obj: &Map<String, Value>) -> Map<String, Value> {
    match obj.get("attributes") {
        None => Map::new(),
        Some(Value::Object(map)) => {
            let mut own = ValidationErrors::default();
            for (k, v) in map {
                if !(v.is_null() || v.is_string()) {
                    own.push(&["body", "attributes", k], "string_type", "Input should be a valid string");
                }
            }
            if own.is_empty() && map.len() > 16 {
                own.push(
                    &["body", "attributes"],
                    "too_long",
                    "Dictionary should have at most 16 items after validation, not more",
                );
            }
            errors.extend(own);
            map.clone()
        }
        Some(_) => {
            errors.push(&["body", "attributes"], "dict_type", "Input should be a valid dictionary");
            Map::new()
        }
    }
}

fn literal(errors: &mut ValidationErrors, loc: &[&str], value: &Value, allowed: &[&str], message: &str) -> Option<String> {
    match value.as_str() {
        Some(s) if allowed.contains(&s) => Some(s.to_owned()),
        _ => {
            errors.push(loc, "literal_error", message);
            None
        }
    }
}

fn status_ok(status: &str) -> bool {
    status == "all" || STATUSES.contains(&status)
}

// ---------------------------------------------------------------- reading

#[derive(Serialize)]
struct ClaimRef {
    id: i64,
    title: String,
    member: String,
    state: String,
    season_number: Option<i32>,
    variant_key: String,
}

#[derive(Serialize)]
struct SightingOut {
    id: i64,
    source: String,
    source_label: String,
    source_mode: String,
    source_item_id: String,
    raw_name: String,
    url: Option<String>,
    published_at: Ts,
    ingested_at: Ts,
    updated_at: Ts,
    status: String,
    reason: Option<String>,
    message: Option<&'static str>,
    detail: Option<String>,
    evidence: Value,
    external_ids: Value,
    parsed: Option<Value>,
    release_id: Option<i64>,
    release_name: Option<String>,
    claim: Option<ClaimRef>,
    /// The manager who confirmed a sighting from a review-mode source.
    confirmed_by: Option<String>,
    confirmed_at: Option<Ts>,
    /// A manager's resolution, applied over the name, the adapter's evidence
    /// and the external IDs.
    resolved: Option<Value>,
    resolved_by: Option<String>,
    attempts: i32,
    last_error: Option<String>,
    /// Its source withdrew the item.
    withdrawn_at: Option<Ts>,
}

#[derive(sqlx::FromRow)]
struct SightingRow {
    id: i64,
    source: String,
    source_label: String,
    source_mode: String,
    source_item_id: String,
    raw_name: String,
    url: Option<String>,
    published_at: Ts,
    ingested_at: Ts,
    updated_at: Ts,
    match_status: String,
    match_reason: Option<String>,
    match_detail: Option<String>,
    evidence: Value,
    external_ids: Value,
    parsed: Option<Value>,
    release_id: Option<i64>,
    release_name: Option<String>,
    claim_id: Option<i64>,
    confirmed_by: Option<i64>,
    confirmed_at: Option<Ts>,
    resolved_evidence: Option<Value>,
    attempts: i32,
    last_error: Option<String>,
    withdrawn_at: Option<Ts>,
}

const SIGHTING_SELECT: &str = "SELECT s.id, rs.name AS source, rs.label AS source_label, rs.mode AS source_mode, \
        s.source_item_id, s.raw_name, s.url, s.published_at, s.ingested_at, s.updated_at, s.match_status, \
        s.match_reason, s.match_detail, s.evidence, s.external_ids, s.parsed, s.release_id, \
        r.name AS release_name, s.claim_id, s.confirmed_by, s.confirmed_at, s.resolved_evidence, s.attempts, \
        s.last_error, s.withdrawn_at \
    FROM sighting s JOIN release_source rs ON rs.id = s.source_id LEFT JOIN release r ON r.id = s.release_id";

fn public_resolution(resolved: Option<&Value>) -> Option<Value> {
    let obj = resolved.filter(|v| settings::truthy(v))?.as_object()?;
    Some(Value::Object(
        RESOLUTION_KEYS.iter().filter_map(|k| obj.get(*k).map(|v| ((*k).to_owned(), v.clone()))).collect(),
    ))
}

async fn sightings_out(db: &mut PgConnection, rows: Vec<SightingRow>) -> sqlx::Result<Vec<SightingOut>> {
    let claim_ids: Vec<i64> = rows.iter().filter_map(|s| s.claim_id).collect();
    let claims: Vec<(i64, String, String, String, Option<i32>, String)> = sqlx::query_as(
        "SELECT c.id, c.title_snapshot, u.username, c.state, c.season_number, c.variant_key \
         FROM claim c JOIN app_user u ON u.id = c.member_id WHERE c.id = ANY($1)",
    )
    .bind(&claim_ids)
    .fetch_all(&mut *db)
    .await?;
    let mut claims: HashMap<i64, ClaimRef> = claims
        .into_iter()
        .map(|(id, title, member, state, season_number, variant_key)| {
            (id, ClaimRef { id, title, member, state, season_number, variant_key })
        })
        .collect();
    let resolver = |s: &SightingRow| -> Option<i64> {
        s.resolved_evidence.as_ref().and_then(|r| r.get("by")).and_then(Value::as_i64)
    };
    let people: Vec<i64> = rows.iter().flat_map(|s| [s.confirmed_by, resolver(s)]).flatten().collect();
    let names: HashMap<i64, String> = sqlx::query_as("SELECT id, username FROM app_user WHERE id = ANY($1)")
        .bind(&people)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect();
    Ok(rows
        .into_iter()
        .map(|s| SightingOut {
            message: s.match_reason.as_deref().and_then(reason_label),
            claim: s.claim_id.and_then(|id| claims.remove(&id)),
            confirmed_by: s.confirmed_by.and_then(|id| names.get(&id).cloned()),
            resolved_by: resolver(&s).and_then(|id| names.get(&id).cloned()),
            resolved: public_resolution(s.resolved_evidence.as_ref()),
            id: s.id,
            source: s.source,
            source_label: s.source_label,
            source_mode: s.source_mode,
            source_item_id: s.source_item_id,
            raw_name: s.raw_name,
            url: s.url,
            published_at: s.published_at,
            ingested_at: s.ingested_at,
            updated_at: s.updated_at,
            status: s.match_status,
            reason: s.match_reason,
            detail: s.match_detail,
            evidence: s.evidence,
            external_ids: s.external_ids,
            parsed: s.parsed,
            release_id: s.release_id,
            release_name: s.release_name,
            confirmed_at: s.confirmed_at,
            attempts: s.attempts,
            last_error: s.last_error,
            withdrawn_at: s.withdrawn_at,
        })
        .collect())
}

/// The review list's filters as SQL over `sighting s`, with their values.
struct Filters {
    sql: Vec<String>,
    text: Vec<String>,
    source_id: Option<i64>,
}

/// Placeholders: $1 is the source id (possibly null), text values follow.
fn filters(status: &str, source_id: Option<i64>, q: Option<&str>, reason: Option<&str>) -> Filters {
    let mut f = Filters { sql: Vec::new(), text: Vec::new(), source_id };
    if status != "all" {
        f.text.push(status.to_owned());
        f.sql.push(format!("s.match_status = ${}", f.text.len() + 1));
    }
    if source_id.is_some() {
        f.sql.push("s.source_id = $1".into());
    }
    if let Some(q) = q.filter(|q| !q.is_empty()) {
        f.text.push(like(q));
        f.sql.push(format!("s.raw_name ILIKE ${} ESCAPE '\\'", f.text.len() + 1));
    }
    if let Some(reason) = reason.filter(|r| !r.is_empty()) {
        f.text.push(reason.to_owned());
        f.sql.push(format!("s.match_reason = ${}", f.text.len() + 1));
    }
    f
}

impl Filters {
    fn condition(&self) -> String {
        if self.sql.is_empty() { "TRUE".into() } else { self.sql.join(" AND ") }
    }

    fn query<'q, O>(&'q self, sql: &'q str) -> sqlx::query::QueryAs<'q, sqlx::Postgres, O, sqlx::postgres::PgArguments>
    where
        O: for<'r> sqlx::FromRow<'r, sqlx::postgres::PgRow>,
    {
        let mut q = sqlx::query_as(sql).bind(self.source_id);
        for t in &self.text {
            q = q.bind(t);
        }
        q
    }

    fn scalar<'q, O>(&'q self, sql: &'q str) -> sqlx::query::QueryScalar<'q, sqlx::Postgres, O, sqlx::postgres::PgArguments>
    where
        O: Send + Unpin + for<'r> sqlx::Decode<'r, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
    {
        let mut q = sqlx::query_scalar(sql).bind(self.source_id);
        for t in &self.text {
            q = q.bind(t);
        }
        q
    }

    fn next(&self) -> usize {
        self.text.len() + 2
    }
}

#[derive(Serialize)]
struct ReasonCount {
    code: String,
    label: String,
    count: i64,
}

#[derive(Serialize)]
struct SightingPage {
    items: Vec<SightingOut>,
    total: i64,
    page: i64,
    page_size: i64,
    /// Unresolved count over all sources, for the navigation badge.
    unresolved: i64,
    /// Reasons under the status, source and text filters (not the reason
    /// filter), most common first.
    reasons: Vec<ReasonCount>,
}

async fn list_sightings(
    State(state): State<AppState>,
    Manager(_): Manager,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<SightingPage>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let status = one("status").unwrap_or_else(|| "unresolved".into());
    if !status_ok(&status) {
        status_error(&mut errors, "query");
    }
    let source_id = query_int(&mut errors, "source_id", one("source_id").as_deref());
    let q = one("q");
    if q.as_deref().is_some_and(|q| q.chars().count() > 100) {
        errors.push(&["query", "q"], "string_too_long", "String should have at most 100 characters");
    }
    let reason = one("reason");
    if reason.as_deref().is_some_and(|r| r.chars().count() > 64) {
        errors.push(&["query", "reason"], "string_too_long", "String should have at most 64 characters");
    }
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, i64::MAX);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(50));

    let mut db = state.pool.acquire().await?;
    let f = filters(&status, source_id, q.as_deref(), reason.as_deref());
    let cond = f.condition();
    let count_sql = format!("SELECT count(*) FROM sighting s WHERE {cond}");
    let total: i64 = f.scalar(&count_sql).fetch_one(&mut *db).await?;
    let n = f.next();
    let rows_sql = format!(
        "{SIGHTING_SELECT} WHERE {cond} ORDER BY s.updated_at DESC, s.id DESC OFFSET ${n} LIMIT ${}",
        n + 1
    );
    let rows: Vec<SightingRow> = f
        .query(&rows_sql)
        .bind((page - 1).saturating_mul(page_size))
        .bind(page_size)
        .fetch_all(&mut *db)
        .await?;
    let unresolved: i64 = sqlx::query_scalar("SELECT count(*) FROM sighting WHERE match_status = 'unresolved'")
        .fetch_one(&mut *db)
        .await?;
    let rf = filters(&status, source_id, q.as_deref(), None);
    let reasons_sql = format!(
        "SELECT s.match_reason, count(*) FROM sighting s WHERE {} GROUP BY s.match_reason \
         ORDER BY count(*) DESC, s.match_reason",
        rf.condition()
    );
    let reasons: Vec<(Option<String>, i64)> = rf.query(&reasons_sql).fetch_all(&mut *db).await?;
    let reasons = reasons
        .into_iter()
        .filter_map(|(code, count)| {
            let code = code.filter(|c| !c.is_empty())?;
            Some(ReasonCount { label: reason_label(&code).map_or_else(|| code.clone(), str::to_owned), code, count })
        })
        .collect();
    let items = sightings_out(&mut db, rows).await?;
    Ok(Json(SightingPage { items, total, page, page_size, unresolved, reasons }))
}

async fn one_sighting(db: &mut PgConnection, sighting_id: i64) -> ApiResult<SightingOut> {
    let rows: Vec<SightingRow> = sqlx::query_as(&format!("{SIGHTING_SELECT} WHERE s.id = $1"))
        .bind(sighting_id)
        .fetch_all(&mut *db)
        .await?;
    if rows.is_empty() {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such sighting."));
    }
    Ok(sightings_out(db, rows).await?.remove(0))
}

// ---------------------------------------------------------------- single sightings

#[derive(sqlx::FromRow)]
struct Locked {
    id: i64,
    source_id: i64,
    source_item_id: String,
    raw_name: String,
    published_at: DateTime<Utc>,
    url: Option<String>,
    updated_at: DateTime<Utc>,
    match_status: String,
    match_reason: Option<String>,
    release_id: Option<i64>,
    confirmed_at: Option<DateTime<Utc>>,
    resolved_evidence: Option<Value>,
    withdrawn_at: Option<DateTime<Utc>>,
}

async fn locked_sighting(db: &mut PgConnection, sighting_id: i64) -> ApiResult<Locked> {
    sqlx::query_as(
        "SELECT id, source_id, source_item_id, raw_name, published_at, url, updated_at, match_status, match_reason, \
                release_id, confirmed_at, resolved_evidence, withdrawn_at \
         FROM sighting WHERE id = $1 FOR UPDATE",
    )
    .bind(sighting_id)
    .fetch_optional(db)
    .await?
    .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such sighting."))
}

fn not_completed(s: &Locked) -> ApiResult<()> {
    if s.match_reason.as_deref() == Some("completed") {
        return Err(claim_error(409, "completed", "This sighting completed a claim."));
    }
    Ok(())
}

fn not_withdrawn(s: &Locked) -> ApiResult<()> {
    if s.withdrawn_at.is_some() {
        return Err(claim_error(409, "withdrawn", "Its source withdrew this item; it comes back if the source sends it."));
    }
    Ok(())
}

fn require_revision(s: &Locked, updated_at: Option<DateTime<Utc>>) -> ApiResult<()> {
    if updated_at != Some(s.updated_at) {
        return Err(claim_error(409, "sighting_changed", "The sighting changed. Reload it and review again."));
    }
    Ok(())
}

const REQUEUE_SQL: &str = "match_status = 'pending', match_reason = NULL, match_detail = NULL, last_error = NULL, \
     attempts = 0, next_attempt_at = NULL";

async fn requeue(db: &mut PgConnection, sighting_id: i64) -> sqlx::Result<()> {
    sqlx::query(&format!("UPDATE sighting SET {REQUEUE_SQL} WHERE id = $1"))
        .bind(sighting_id)
        .execute(db)
        .await?;
    Ok(())
}

fn sighting_target(s: &Locked) -> Target {
    Target::new("sighting", Some(s.id), &s.raw_name)
}

fn dismissed_detail(user: &User, note: &str) -> String {
    if note.is_empty() {
        format!("Dismissed by {}.", user.username)
    } else {
        format!("Dismissed by {}: {note}", user.username)
    }
}

async fn dismiss(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(sighting_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<Json<SightingOut>> {
    let obj = object_body(&body)?;
    let mut errors = ValidationErrors::default();
    let reason = opt_string(&mut errors, &obj, "reason", 0, 500);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let s = locked_sighting(&mut tx, sighting_id).await?;
    not_completed(&s)?;
    let note = reason.as_deref().unwrap_or("").trim().to_owned();
    sqlx::query("UPDATE sighting SET match_status = 'dismissed', match_detail = $2 WHERE id = $1")
        .bind(s.id)
        .bind(dismissed_detail(&authed.user, &note))
        .execute(&mut *tx)
        .await?;
    let details = Map::from_iter([("reason".to_owned(), if note.is_empty() { Value::Null } else { json!(note) })]);
    activity::record(&mut tx, Some(&authed.user), "sighting.dismissed", sighting_target(&s), details).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_sighting(&mut db, sighting_id).await?))
}

/// Queue the sighting for matching again (the worker picks it up).
async fn rematch(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(sighting_id): PathParams<i64>,
) -> ApiResult<Json<SightingOut>> {
    let mut tx = state.pool.begin().await?;
    let s = locked_sighting(&mut tx, sighting_id).await?;
    not_completed(&s)?;
    not_withdrawn(&s)?;
    requeue(&mut tx, s.id).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "sighting.rematched", sighting_target(&s)).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_sighting(&mut db, sighting_id).await?))
}

/// Vouch for a sighting (from a review-mode source), then match it again at
/// once, as if its source were trusted. The body (`updated_at`) is optional
/// in the schema, but without it the revision never matches.
async fn confirm(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(sighting_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<Json<SightingOut>> {
    let updated_at = if body.is_empty() || serde_json::from_slice::<Value>(&body).is_ok_and(|v| v.is_null()) {
        None
    } else {
        let obj = object_body(&body)?;
        let mut errors = ValidationErrors::default();
        let t = required_time(&mut errors, &obj, "updated_at");
        errors.finish()?;
        t
    };
    let mut tx = state.pool.begin().await?;
    let s = locked_sighting(&mut tx, sighting_id).await?;
    not_completed(&s)?;
    not_withdrawn(&s)?;
    require_revision(&s, updated_at)?;
    sqlx::query(&format!(
        "UPDATE sighting SET confirmed_at = coalesce(confirmed_at, now()), \
         confirmed_by = CASE WHEN confirmed_at IS NULL THEN $2 ELSE confirmed_by END, {REQUEUE_SQL} WHERE id = $1"
    ))
    .bind(s.id)
    .bind(authed.user.id)
    .execute(&mut *tx)
    .await?;
    process_sighting(&mut tx, s.id).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "sighting.confirmed", sighting_target(&s)).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_sighting(&mut db, sighting_id).await?))
}

struct ResolveIn {
    attributes: Map<String, Value>,
    title: Option<(String, i64)>,
    season: Option<i64>,
}

fn parse_resolve(obj: &Map<String, Value>) -> ApiResult<(DateTime<Utc>, ResolveIn)> {
    let mut errors = ValidationErrors::default();
    let updated_at = required_time(&mut errors, obj, "updated_at");
    let attributes = attributes(&mut errors, obj);
    let title = match present(obj, "title") {
        None => None,
        Some(Value::Object(t)) => {
            let media_type = match t.get("media_type") {
                None => {
                    errors.push(&["body", "title", "media_type"], "missing", "Field required");
                    None
                }
                Some(v) => literal(&mut errors, &["body", "title", "media_type"], v, &["movie", "tv"], "Input should be 'movie' or 'tv'"),
            };
            let tmdb_id = match t.get("tmdb_id") {
                None => {
                    errors.push(&["body", "title", "tmdb_id"], "missing", "Field required");
                    None
                }
                Some(Value::Number(n)) if n.is_i64() => {
                    let id = n.as_i64().unwrap_or_default();
                    if id < 1 {
                        errors.push(&["body", "title", "tmdb_id"], "greater_than_equal", "Input should be greater than or equal to 1");
                        None
                    } else {
                        Some(id)
                    }
                }
                Some(_) => {
                    errors.push(&["body", "title", "tmdb_id"], "int_parsing", "Input should be a valid integer");
                    None
                }
            };
            media_type.zip(tmdb_id)
        }
        Some(_) => {
            errors.push(&["body", "title"], "model_attributes_type", "Input should be a valid dictionary or object to extract fields from");
            None
        }
    };
    let season = opt_int(&mut errors, obj, "season", Some(0), Some(1000));
    errors.finish()?;
    Ok((updated_at.unwrap_or_default(), ResolveIn { attributes, title, season }))
}

/// The stored resolution, checked against the profile and the catalog.
async fn resolution(db: &mut PgConnection, body: &ResolveIn) -> ApiResult<Map<String, Value>> {
    if body.attributes.is_empty() && body.title.is_none() && body.season.is_none() {
        return Err(claim_error(422, "empty", "Pick a variant, a title or a season."));
    }
    let profile = current_profile(db).await?;
    let definition = &profile.definition;
    for (key, value) in &body.attributes {
        let attr = definition.attributes.iter().find(|a| &a.key == key);
        let qual = definition.qualifiers.iter().find(|q| &q.key == key);
        let (label, values) = match (attr, qual) {
            (Some(a), _) => (&a.label, &a.values),
            (None, Some(q)) => (&q.label, &q.values),
            (None, None) => {
                let repr = py_value_repr(Some(&json!(key)));
                return Err(claim_error(422, "unknown_attribute", format!("The profile has no {repr}.")));
            }
        };
        let Some(value) = value.as_str() else {
            if attr.is_some() {
                return Err(claim_error(422, "value_required", format!("Pick a value for {label}.")));
            }
            continue;
        };
        if !values.iter().any(|v| v.key == value) {
            let repr = py_value_repr(Some(&json!(value)));
            return Err(claim_error(422, "unknown_value", format!("{label} has no value {repr}.")));
        }
    }
    let mut out = Map::new();
    if !body.attributes.is_empty() {
        out.insert("attributes".into(), Value::Object(body.attributes.clone()));
    }
    if let Some((media_type, tmdb_id)) = &body.title {
        let known: Option<i64> =
            sqlx::query_scalar("SELECT tmdb_id FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
                .bind(media_type)
                .bind(tmdb_id)
                .fetch_optional(&mut *db)
                .await?;
        if known.is_none() {
            return Err(claim_error(422, "unknown_title", "That title is not in the catalog."));
        }
        if media_type == "movie" && body.season.is_some() {
            return Err(claim_error(422, "movie_season", "A movie has no season."));
        }
        out.insert("title".into(), json!({"media_type": media_type, "tmdb_id": tmdb_id}));
    }
    if let Some(season) = body.season {
        out.insert("season".into(), json!(season));
    }
    Ok(out)
}

/// Say what the release is, where matching couldn't tell, then match it again
/// at once. Resolving also confirms the sighting.
async fn resolve(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(sighting_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<Json<SightingOut>> {
    let obj = object_body(&body)?;
    let (updated_at, body) = parse_resolve(&obj)?;
    let mut tx = state.pool.begin().await?;
    let s = locked_sighting(&mut tx, sighting_id).await?;
    not_completed(&s)?;
    not_withdrawn(&s)?;
    require_revision(&s, Some(updated_at))?;
    let mode: Option<String> = sqlx::query_scalar("SELECT mode FROM release_source WHERE id = $1")
        .bind(s.source_id)
        .fetch_optional(&mut *tx)
        .await?;
    if mode.as_deref() == Some("observe") {
        return Err(claim_error(409, "observe_source", "Its source only observes; its sightings never complete claims."));
    }
    if s.match_status != "unresolved" && s.match_status != "ignored" {
        return Err(claim_error(409, "not_in_review", "Only a sighting in review can be resolved."));
    }
    let mut stored = resolution(&mut tx, &body).await?;
    let previous_confirms = s.resolved_evidence.as_ref().and_then(|r| r.get("confirms")).is_some_and(settings::truthy);
    stored.insert("confirms".into(), json!(previous_confirms || s.confirmed_at.is_none()));
    stored.insert("by".into(), json!(authed.user.id));
    sqlx::query(&format!(
        "UPDATE sighting SET resolved_evidence = $3, confirmed_at = coalesce(confirmed_at, now()), \
         confirmed_by = CASE WHEN confirmed_at IS NULL THEN $2 ELSE confirmed_by END, {REQUEUE_SQL} WHERE id = $1"
    ))
    .bind(s.id)
    .bind(authed.user.id)
    .bind(Value::Object(stored))
    .execute(&mut *tx)
    .await?;
    process_sighting(&mut tx, s.id).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "sighting.resolved", sighting_target(&s)).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_sighting(&mut db, sighting_id).await?))
}

/// Forget a resolution (and the confirmation it brought; one made before
/// stays), then match the sighting again at once as its source sent it.
async fn clear_resolution(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(sighting_id): PathParams<i64>,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<SightingOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let mut errors = ValidationErrors::default();
    let updated_at = match pairs.iter().rev().find(|(k, _)| k == "updated_at") {
        None => {
            errors.push(&["query", "updated_at"], "missing", "Field required");
            None
        }
        Some((_, v)) => time_field(&mut errors, &["query", "updated_at"], &json!(v)).map(|t| t.with_timezone(&Utc)),
    };
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let s = locked_sighting(&mut tx, sighting_id).await?;
    not_completed(&s)?;
    not_withdrawn(&s)?;
    require_revision(&s, updated_at)?;
    let Some(resolved) = &s.resolved_evidence else {
        return Err(claim_error(409, "not_resolved", "This sighting has no resolution."));
    };
    let unconfirm = resolved.get("confirms").is_some_and(settings::truthy);
    sqlx::query(&format!(
        "UPDATE sighting SET resolved_evidence = NULL, \
         confirmed_at = CASE WHEN $2 THEN NULL ELSE confirmed_at END, \
         confirmed_by = CASE WHEN $2 THEN NULL ELSE confirmed_by END, {REQUEUE_SQL} WHERE id = $1"
    ))
    .bind(s.id)
    .bind(unconfirm)
    .execute(&mut *tx)
    .await?;
    process_sighting(&mut tx, s.id).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "sighting.resolution_cleared", sighting_target(&s)).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(one_sighting(&mut db, sighting_id).await?))
}

// ---------------------------------------------------------------- bulk

#[derive(Serialize)]
struct BulkOut {
    count: i64,
}

/// Dismiss, match again or resolve every sighting the filters select. Send
/// `dry_run` first; the real call sends its count back as `expected`.
async fn bulk(State(state): State<AppState>, Manager(authed): Manager, body: Bytes) -> ApiResult<Json<BulkOut>> {
    let obj = object_body(&body)?;
    let mut errors = ValidationErrors::default();
    let action = match obj.get("action") {
        None => {
            errors.push(&["body", "action"], "missing", "Field required");
            None
        }
        Some(v) => literal(&mut errors, &["body", "action"], v, &["dismiss", "rematch", "resolve"], "Input should be 'dismiss', 'rematch' or 'resolve'"),
    };
    let status = match obj.get("status") {
        None => Some("unresolved".to_owned()),
        Some(v) => match v.as_str() {
            Some(s) if status_ok(s) => Some(s.to_owned()),
            _ => {
                status_error(&mut errors, "body");
                None
            }
        },
    };
    let source_id = opt_int(&mut errors, &obj, "source_id", None, None);
    let q = opt_string(&mut errors, &obj, "q", 0, 100);
    let reason = opt_string(&mut errors, &obj, "reason", 0, 64);
    let note = opt_string(&mut errors, &obj, "note", 0, 500);
    let attrs = attributes(&mut errors, &obj);
    let dry_run = match present(&obj, "dry_run") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => {
            errors.push(&["body", "dry_run"], "bool_parsing", "Input should be a valid boolean, unable to interpret input");
            false
        }
    };
    let expected = opt_int(&mut errors, &obj, "expected", Some(0), None);
    errors.finish()?;
    let (action, status) = (action.unwrap_or_default(), status.unwrap_or_default());

    let mut tx = state.pool.begin().await?;
    if action == "resolve" {
        let wanted = ResolveIn { attributes: attrs.clone(), title: None, season: None };
        let r = resolution(&mut tx, &wanted).await?;
        if r.keys().any(|k| k != "attributes") || r.is_empty() {
            return Err(claim_error(422, "empty", "Pick the variant to resolve them to."));
        }
    }
    let f = filters(&status, source_id, q.as_deref(), reason.as_deref());
    let mut cond = vec![f.condition(), "(s.match_reason IS NULL OR s.match_reason <> 'completed')".to_owned()];
    match action.as_str() {
        "dismiss" => cond.push("s.match_status IN ('unresolved', 'ignored', 'matched')".into()),
        _ => cond.push("s.withdrawn_at IS NULL".into()),
    }
    if action == "rematch" {
        cond.push("s.match_status <> 'pending'".into());
    }
    if action == "resolve" {
        cond.push("s.match_status IN ('unresolved', 'ignored')".into());
        cond.push("s.source_id NOT IN (SELECT id FROM release_source WHERE mode = 'observe')".into());
    }
    let cond = cond.join(" AND ");
    let count_sql = format!("SELECT count(*) FROM sighting s WHERE {cond}");
    let count: i64 = f.scalar(&count_sql).fetch_one(&mut *tx).await?;
    if dry_run {
        return Ok(Json(BulkOut { count }));
    }
    if expected != Some(count) {
        return Err(claim_error(409, "selection_changed", format!("The selection changed ({count} now). Check it again.")));
    }
    if count == 0 {
        return Ok(Json(BulkOut { count: 0 }));
    }
    let n = f.next();
    let clean_note = note.as_deref().unwrap_or("").trim().to_owned();
    let set = match action.as_str() {
        "dismiss" => format!("match_status = 'dismissed', match_detail = ${n}"),
        "rematch" => REQUEUE_SQL.to_owned(),
        // As a single resolution: keep any title or season, merge the
        // attributes; the resolution brought the confirmation unless one was
        // there before.
        _ => format!(
            "{REQUEUE_SQL}, resolved_evidence = coalesce(resolved_evidence, '{{}}'::jsonb) || jsonb_build_object( \
               'attributes', coalesce(resolved_evidence->'attributes', '{{}}'::jsonb) || ${n}::jsonb, \
               'by', ${m}::bigint, \
               'confirms', coalesce((resolved_evidence->>'confirms')::boolean, false) OR confirmed_at IS NULL), \
             confirmed_at = coalesce(confirmed_at, now()), confirmed_by = coalesce(confirmed_by, ${m}::bigint)",
            m = n + 1
        ),
    };
    let update_sql = format!("UPDATE sighting s SET {set} WHERE {cond}");
    let mut update = sqlx::query(&update_sql).bind(f.source_id);
    for t in &f.text {
        update = update.bind(t);
    }
    update = match action.as_str() {
        "dismiss" => update.bind(dismissed_detail(&authed.user, &clean_note)),
        "rematch" => update,
        _ => update.bind(Value::Object(attrs.clone())).bind(authed.user.id),
    };
    update.execute(&mut *tx).await?;
    let mut filters_used = Map::new();
    filters_used.insert("status".into(), json!(status));
    if let Some(id) = source_id {
        filters_used.insert("source_id".into(), json!(id));
    }
    if let Some(q) = &q {
        filters_used.insert("q".into(), json!(q));
    }
    if let Some(r) = &reason {
        filters_used.insert("reason".into(), json!(r));
    }
    let mut details = Map::new();
    details.insert("count".into(), json!(count));
    details.insert("filters".into(), Value::Object(filters_used));
    details.insert(
        "note".into(),
        if action == "dismiss" && !clean_note.is_empty() { json!(clean_note) } else { Value::Null },
    );
    details.insert("attributes".into(), if attrs.is_empty() { Value::Null } else { Value::Object(attrs) });
    let activity_action = match action.as_str() {
        "dismiss" => "sighting.bulk_dismissed",
        "rematch" => "sighting.bulk_rematched",
        _ => "sighting.bulk_resolved",
    };
    activity::record(&mut tx, Some(&authed.user), activity_action, Target::new("site", None, format!("{count} sightings")), details)
        .await?;
    tx.commit().await?;
    Ok(Json(BulkOut { count }))
}

// ---------------------------------------------------------------- completion

async fn require_completion_permission(db: &mut PgConnection, user: &User) -> ApiResult<()> {
    if settings::get_str(&mut *db, "claims.manual_completion_role").await? == "admin" && !user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    Ok(())
}

async fn complete_manually_in(
    db: &mut PgConnection,
    manager: &User,
    claim_id: i64,
    reason: &str,
    sighting: Option<&Locked>,
) -> ApiResult<Claim> {
    let release = match sighting.and_then(|s| s.release_id) {
        Some(id) => ReleaseRef::by_id(db, id).await?,
        None => None,
    };
    let sref = sighting.map(|s| SightingRef {
        id: s.id,
        source_id: s.source_id,
        source_item_id: s.source_item_id.clone(),
        published_at: s.published_at,
        url: s.url.clone(),
    });
    let completion =
        Completion { mode: "manual", reason: Some(reason), actor: Some(manager), release: release.as_ref(), sighting: sref.as_ref() };
    let Some(claim) = complete_claim(db, claim_id, completion).await? else {
        if Claim::by_id(db, claim_id).await?.is_none() {
            return Err(claim_error(404, "not_found", "No such claim."));
        }
        return Err(claim_error(409, "not_active", "This claim is no longer active."));
    };
    let mut details = Map::new();
    details.insert("reason".into(), json!(reason));
    details.insert("sighting".into(), sighting.map_or(Value::Null, |s| json!(s.raw_name)));
    details.extend(claim_details(db, &claim).await?);
    activity::record(db, Some(manager), "claim.completed", claim_target(&claim), details).await?;
    if let Some(s) = sighting {
        sqlx::query(
            "UPDATE sighting SET match_status = 'matched', match_reason = 'completed', match_detail = $2, \
             claim_id = $3, matched_at = now() WHERE id = $1",
        )
        .bind(s.id)
        .bind(format!("Completed by {}: {reason}", manager.username))
        .bind(claim.id)
        .execute(&mut *db)
        .await?;
    }
    Ok(claim)
}

async fn complete_manually(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(claim_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let obj = object_body(&body)?;
    let mut errors = ValidationErrors::default();
    let reason = match obj.get("reason") {
        None => {
            errors.push(&["body", "reason"], "missing", "Field required");
            None
        }
        Some(Value::Null) => {
            errors.push(&["body", "reason"], "string_type", "Input should be a valid string");
            None
        }
        Some(_) => opt_string(&mut errors, &obj, "reason", 1, 500),
    };
    let sighting_id = opt_int(&mut errors, &obj, "sighting_id", None, None);
    let sighting_updated_at = present(&obj, "sighting_updated_at")
        .and_then(|v| time_field(&mut errors, &["body", "sighting_updated_at"], v))
        .map(|t| t.with_timezone(&Utc));
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    require_completion_permission(&mut tx, &authed.user).await?;
    let reason = reason.unwrap_or_default().trim().to_owned();
    if reason.is_empty() {
        return Err(claim_error(422, "reason_required", "Give a reason for completing the claim."));
    }
    let sighting = match sighting_id {
        Some(id) => {
            let s = locked_sighting(&mut tx, id).await?;
            not_withdrawn(&s)?;
            require_revision(&s, sighting_updated_at)?;
            Some(s)
        }
        None => None,
    };
    let claim = complete_manually_in(&mut tx, &authed.user, claim_id, &reason, sighting.as_ref()).await?;
    tx.commit().await?;
    Ok(Json(json!({"id": claim.id, "state": claim.state})))
}

#[derive(Serialize, sqlx::FromRow)]
struct CompletionRequestOut {
    claim_id: i64,
    title: String,
    season_number: Option<i32>,
    #[sqlx(skip)]
    variant_label: String,
    #[serde(skip)]
    variant_key: String,
    member: String,
    requested_at: Ts,
    reason: String,
    release_url: Option<String>,
}

async fn completion_requests(
    State(state): State<AppState>,
    Manager(authed): Manager,
) -> ApiResult<Json<Vec<CompletionRequestOut>>> {
    let mut db = state.pool.acquire().await?;
    require_completion_permission(&mut db, &authed.user).await?;
    let profile = current_profile(&mut db).await?;
    let mut rows: Vec<CompletionRequestOut> = sqlx::query_as(
        "SELECT c.id AS claim_id, c.title_snapshot AS title, c.season_number, c.variant_key, u.username AS member, \
                c.completion_requested_at AS requested_at, c.completion_request_reason AS reason, \
                c.completion_request_url AS release_url \
         FROM claim c JOIN app_user u ON u.id = c.member_id \
         WHERE c.state = 'active' AND c.completion_requested_at IS NOT NULL \
         ORDER BY c.completion_requested_at, c.id LIMIT 50",
    )
    .fetch_all(&mut *db)
    .await?;
    for r in &mut rows {
        r.variant_label = profile.label_or_key(&r.variant_key);
    }
    Ok(Json(rows))
}

async fn review_completion_request(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(claim_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<StatusCode> {
    let obj = object_body(&body)?;
    let mut errors = ValidationErrors::default();
    let requested_at = required_time(&mut errors, &obj, "requested_at");
    let decision = match obj.get("decision") {
        None => {
            errors.push(&["body", "decision"], "missing", "Field required");
            None
        }
        Some(v) => literal(&mut errors, &["body", "decision"], v, &["approve", "decline"], "Input should be 'approve' or 'decline'"),
    };
    let reason = opt_string(&mut errors, &obj, "reason", 0, 500);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    require_completion_permission(&mut tx, &authed.user).await?;
    let claim = locked_claim(&mut tx, claim_id).await?;
    require_active(&claim)?;
    let request_reason = claim.completion_request_reason.clone();
    let Some(request_reason) = request_reason.filter(|_| claim.completion_requested_at == requested_at) else {
        return Err(claim_error(409, "completion_request_changed", "This request has changed. Reload the queue."));
    };
    if decision.as_deref() == Some("approve") {
        complete_manually_in(&mut tx, &authed.user, claim_id, &request_reason, None).await?;
    } else {
        let reason = reason.as_deref().unwrap_or("").trim().to_owned();
        if reason.is_empty() {
            return Err(claim_error(422, "reason_required", "Give a reason for declining the request."));
        }
        let mut details = Map::from_iter([("reason".to_owned(), json!(reason))]);
        details.extend(claim_details(&mut tx, &claim).await?);
        activity::record(&mut tx, Some(&authed.user), "claim.completion_declined", claim_target(&claim), details).await?;
        let described = describe_claim(&mut tx, &claim).await?;
        notify_owner(
            &mut tx,
            &claim,
            Some(&authed.user),
            "completion_declined",
            "Completion request declined",
            &format!("Your request to complete {described} was declined. Reason: {reason}"),
        )
        .await?;
        sqlx::query(
            "UPDATE claim SET completion_requested_at = NULL, completion_request_reason = NULL, \
             completion_request_url = NULL WHERE id = $1",
        )
        .bind(claim.id)
        .execute(&mut *tx)
        .await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- deliveries

const DELIVERY_ERROR: &str = "Completion delivery failed. See the worker logs.";
const CONSUMER_ERROR: &str = "Completion consumer reported a problem. See the worker logs.";

#[derive(Serialize)]
struct ConsumerOut {
    name: String,
    enabled: bool,
    first_seen_at: Option<Ts>,
    last_success_at: Option<Ts>,
    last_error_at: Option<Ts>,
    last_error: Option<&'static str>,
    pending: i64,
    failed: i64,
    delivered: i64,
}

/// Consumers recorded in the database. The Rust core loads none in process
/// (core/PORTING.md), so none is enabled.
async fn list_consumers(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<ConsumerOut>>> {
    let counts: Vec<(String, String, i64)> =
        sqlx::query_as("SELECT consumer, status, count(*) FROM outbox_delivery GROUP BY consumer, status")
            .fetch_all(&state.pool)
            .await?;
    let count = |name: &str, status: &str| {
        counts.iter().find(|(c, s, _)| c == name && s == status).map_or(0, |(_, _, n)| *n)
    };
    #[allow(clippy::type_complexity)]
    let rows: Vec<(String, Option<Ts>, Option<Ts>, Option<Ts>, Option<String>)> = sqlx::query_as(
        "SELECT name, first_seen_at, last_success_at, last_error_at, last_error FROM consumer ORDER BY name",
    )
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(
        rows.into_iter()
            .map(|(name, first_seen_at, last_success_at, last_error_at, last_error)| ConsumerOut {
                enabled: false,
                pending: count(&name, "pending"),
                failed: count(&name, "failed"),
                delivered: count(&name, "delivered"),
                last_error: last_error.filter(|e| !e.is_empty()).map(|_| CONSUMER_ERROR),
                name,
                first_seen_at,
                last_success_at,
                last_error_at,
            })
            .collect(),
    ))
}

#[derive(Serialize, sqlx::FromRow)]
struct DeliveryOut {
    id: i64,
    event_id: String,
    consumer: String,
    status: String,
    attempts: i32,
    next_attempt_at: Ts,
    #[serde(serialize_with = "delivery_error")]
    last_error: Option<String>,
    delivered_at: Option<Ts>,
    event_type: String,
    claim_id: Option<i64>,
    title: Option<String>,
    created_at: Ts,
}

fn delivery_error<S: serde::Serializer>(value: &Option<String>, s: S) -> Result<S::Ok, S::Error> {
    match value.as_deref().filter(|e| !e.is_empty()) {
        Some(_) => s.serialize_str(DELIVERY_ERROR),
        None => s.serialize_none(),
    }
}

async fn list_deliveries(
    State(state): State<AppState>,
    Manager(_): Manager,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<Vec<DeliveryOut>>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let status = one("status").unwrap_or_else(|| "failed".into());
    if !["pending", "delivered", "failed"].contains(&status.as_str()) {
        errors.push(&["query", "status"], "literal_error", "Input should be 'pending', 'delivered' or 'failed'");
    }
    let limit = query_int(&mut errors, "limit", one("limit").as_deref());
    check_range(&mut errors, "limit", limit, 1, 500);
    errors.finish()?;
    let rows: Vec<DeliveryOut> = sqlx::query_as(
        "SELECT d.id, d.event_id::text AS event_id, d.consumer, d.status, d.attempts, d.next_attempt_at, \
                d.last_error, d.delivered_at, e.type AS event_type, e.claim_id, c.title_snapshot AS title, e.created_at \
         FROM outbox_delivery d JOIN outbox_event e ON e.id = d.event_id LEFT JOIN claim c ON c.id = e.claim_id \
         WHERE d.status = $1 ORDER BY e.created_at DESC, d.id DESC LIMIT $2",
    )
    .bind(&status)
    .bind(limit.unwrap_or(100))
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(rows))
}

async fn retry(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(delivery_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    let consumer: Option<String> = sqlx::query_scalar(
        "UPDATE outbox_delivery SET status = 'pending', attempts = 0, next_attempt_at = now() \
         WHERE id = $1 AND status <> 'delivered' RETURNING consumer",
    )
    .bind(delivery_id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some(consumer) = consumer else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such undelivered delivery."));
    };
    activity::record_plain(
        &mut tx,
        Some(&authed.user),
        "delivery.retried",
        Target::new("delivery", Some(delivery_id), format!("#{delivery_id} to {consumer}")),
    )
    .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
