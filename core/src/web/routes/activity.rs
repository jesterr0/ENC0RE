//! Manager activity log (the Python core's `enc0re.web.routes.activity`,
//! docs/scope/activity-log.md): who did what, when. Managers only; entries
//! are written by `crate::activity::record` from the routes that change things.

use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::get;
use axum::{Json, Router};
use chrono::{Duration, NaiveDate, TimeZone, Utc};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection, Postgres, QueryBuilder};

use crate::activity::{ACTIONS, AREAS, PAGE_SIZE, TARGET_TYPES};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::timestamp::parse_date;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{check_range, query_int};
use crate::web::pyval::py_int;
use crate::web::session::Manager;

pub fn router() -> Router<AppState> {
    Router::new().route("/activity", get(get_activity))
}

#[derive(FromRow)]
struct Entry {
    id: i64,
    at: Ts,
    actor_id: Option<i64>,
    actor_name: String,
    action: String,
    target_type: String,
    target_id: Option<i64>,
    target_label: String,
    details: sqlx::types::Json<Map<String, Value>>,
}

#[derive(Serialize)]
struct EntryOut {
    id: i64,
    at: Ts,
    actor_id: Option<i64>,
    actor_name: String,
    action: String,
    area: &'static str,
    /// The sentence after the actor's name; "{target}" marks the target.
    sentence: &'static str,
    target_type: String,
    target_id: Option<i64>,
    target_label: String,
    details: Map<String, Value>,
}

#[derive(Serialize)]
struct AreaOut {
    key: &'static str,
    name: &'static str,
}

#[derive(Serialize, FromRow)]
struct ActorOut {
    id: i64,
    username: String,
}

#[derive(Serialize)]
struct ActivityPageOut {
    total: i64,
    page: i64,
    page_size: i64,
    items: Vec<EntryOut>,
    areas: Vec<AreaOut>,
    actors: Vec<ActorOut>,
    /// The filtered target's newest recorded name (null without a target filter).
    target_label: Option<String>,
}

#[derive(Default)]
struct Filter {
    area: Option<String>,
    actor_id: Option<i64>,
    target_type: Option<String>,
    target_id: Option<i64>,
    since: Option<chrono::DateTime<Utc>>,
    until: Option<chrono::DateTime<Utc>>,
}

fn unprocessable(message: &str) -> ApiError {
    ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, message)
}

/// `member:5`, or a bare type such as `site`.
fn target(value: Option<&str>) -> ApiResult<(Option<String>, Option<i64>)> {
    let Some(value) = value.filter(|v| !v.is_empty()) else { return Ok((None, None)) };
    let (kind, ident) = value.split_once(':').unwrap_or((value, ""));
    if !TARGET_TYPES.contains(&kind) {
        return Err(unprocessable("Unknown target type."));
    }
    if ident.is_empty() {
        return Ok((Some(kind.to_string()), None));
    }
    match py_int(ident) {
        Some(id) => Ok((Some(kind.to_string()), Some(id))),
        None => Err(unprocessable("A target is type:number.")),
    }
}

/// A day in UTC; `end` gives the start of the next day (the range includes it).
fn day(value: Option<NaiveDate>, end: bool) -> Option<chrono::DateTime<Utc>> {
    let start = Utc.from_utc_datetime(&value?.and_hms_opt(0, 0, 0)?);
    Some(if end { start + Duration::days(1) } else { start })
}

fn date_query(errors: &mut ValidationErrors, name: &str, raw: Option<&str>) -> Option<NaiveDate> {
    match parse_date(raw?) {
        Ok(date) => Some(date),
        Err((kind, message)) => {
            errors.push_input(&["query", name], kind, message, raw.unwrap_or_default());
            None
        }
    }
}

fn filtered<'a>(q: &mut QueryBuilder<'a, Postgres>, f: &'a Filter) {
    q.push(" WHERE true");
    if let Some(area) = &f.area {
        let actions: Vec<&str> = ACTIONS.iter().filter(|(_, a, _)| a == area).map(|(k, _, _)| *k).collect();
        q.push(" AND action = ANY(").push_bind(actions).push(")");
    }
    if let Some(actor) = f.actor_id {
        q.push(" AND actor_id = ").push_bind(actor);
    }
    if let Some(kind) = &f.target_type {
        q.push(" AND target_type = ").push_bind(kind);
        if let Some(id) = f.target_id {
            q.push(" AND target_id = ").push_bind(id);
        }
    }
    if let Some(since) = f.since {
        q.push(" AND at >= ").push_bind(since);
    }
    if let Some(until) = f.until {
        q.push(" AND at < ").push_bind(until);
    }
}

/// Newest first, and the total that matches.
async fn list_entries(db: &mut PgConnection, f: &Filter, page: i64) -> sqlx::Result<(Vec<Entry>, i64)> {
    let mut count = QueryBuilder::new("SELECT count(*) FROM activity_entry");
    filtered(&mut count, f);
    let total: i64 = count.build_query_scalar().fetch_one(&mut *db).await?;
    let mut rows = QueryBuilder::new(
        "SELECT id, at, actor_id, actor_name, action, target_type, target_id, target_label, details FROM activity_entry",
    );
    filtered(&mut rows, f);
    rows.push(" ORDER BY at DESC, id DESC OFFSET ").push_bind((page - 1) * PAGE_SIZE).push(" LIMIT ").push_bind(PAGE_SIZE);
    let entries = rows.build_query_as().fetch_all(&mut *db).await?;
    Ok((entries, total))
}

/// The newest name recorded for a target, for the filter's heading.
async fn target_label(db: &mut PgConnection, kind: &str, id: Option<i64>) -> sqlx::Result<Option<String>> {
    sqlx::query_scalar(
        "SELECT target_label FROM activity_entry WHERE target_type = $1 AND ($2::bigint IS NULL OR target_id = $2) \
         ORDER BY at DESC, id DESC LIMIT 1",
    )
    .bind(kind)
    .bind(id)
    .fetch_optional(db)
    .await
}

/// Accounts that have entries, for the filter, by current username. A deleted
/// account's entries keep its name but can't be filtered by it.
async fn actors(db: &mut PgConnection) -> sqlx::Result<Vec<ActorOut>> {
    let mut rows: Vec<ActorOut> = sqlx::query_as(
        "SELECT u.id, u.username FROM app_user u WHERE EXISTS (SELECT 1 FROM activity_entry a WHERE a.actor_id = u.id)",
    )
    .fetch_all(db)
    .await?;
    rows.sort_by_cached_key(|a| a.username.to_lowercase());
    Ok(rows)
}

async fn get_activity(
    State(state): State<AppState>,
    Manager(_): Manager,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<ActivityPageOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let area = one("area");
    let actor = query_int(&mut errors, "actor", one("actor").as_deref());
    let raw_target = one("target");
    if raw_target.as_ref().is_some_and(|t| t.chars().count() > 40) {
        errors.push(&["query", "target"], "string_too_long", "String should have at most 40 characters");
    }
    let since = date_query(&mut errors, "from", one("from").as_deref());
    let until = date_query(&mut errors, "to", one("to").as_deref());
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    errors.finish()?;
    let page = page.unwrap_or(1);

    if area.as_deref().is_some_and(|a| !AREAS.iter().any(|(k, _)| *k == a)) {
        return Err(unprocessable("Unknown area."));
    }
    let (target_type, target_id) = target(raw_target.as_deref())?;
    let f = Filter { area, actor_id: actor, target_type, target_id, since: day(since, false), until: day(until, true) };

    let mut db = state.pool.acquire().await?;
    let (rows, total) = list_entries(&mut db, &f, page).await?;
    let items = rows
        .into_iter()
        .map(|e| {
            let (_, area, sentence) = ACTIONS.iter().find(|(k, _, _)| *k == e.action).copied().unwrap_or(("", "", ""));
            EntryOut {
                id: e.id,
                at: e.at,
                actor_id: e.actor_id,
                actor_name: e.actor_name,
                action: e.action,
                area,
                sentence,
                target_type: e.target_type,
                target_id: e.target_id,
                target_label: e.target_label,
                details: e.details.0,
            }
        })
        .collect();
    let label = match &f.target_type {
        Some(kind) => target_label(&mut db, kind, f.target_id).await?,
        None => None,
    };
    Ok(Json(ActivityPageOut {
        total,
        page,
        page_size: PAGE_SIZE,
        items,
        areas: AREAS.iter().map(|(key, name)| AreaOut { key, name }).collect(),
        actors: actors(&mut db).await?,
        target_label: label,
    }))
}
