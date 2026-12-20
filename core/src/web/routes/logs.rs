//! Admin view of stored log entries (the Python core's
//! `enc0re.web.routes.logs`).

use axum::body::Bytes;
use axum::extract::{RawQuery, State};
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection, QueryBuilder};

use crate::activity::{self, Target};
use crate::error::{ApiResult, ValidationErrors};
use crate::ingest::timestamp::parse_lax;
use crate::logs::{CRITICAL, ERROR, WARNING};
use crate::settings;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{check_range, query_int};
use crate::web::pyval::{self, json_body, loc};
use crate::web::session::Admin;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/settings/logs", get(list_logs))
        .route("/settings/logs/components", get(list_components))
        .route("/settings/logs/config", get(get_log_config).put(put_log_config))
}

const MAX_TEXT: usize = 100;

#[derive(FromRow)]
struct Row {
    id: i64,
    at: Ts,
    last_at: Ts,
    repeat_count: i32,
    level: i16,
    component: String,
    logger: String,
    message: String,
    traceback: Option<String>,
}

#[derive(Serialize)]
struct LogOut {
    id: i64,
    at: Ts,
    last_at: Ts,
    repeat_count: i32,
    level: &'static str,
    component: String,
    logger: String,
    message: String,
    traceback: Option<String>,
}

#[derive(Serialize)]
struct LogPageOut {
    items: Vec<LogOut>,
    /// Pass as before_id to read older entries; null when there are none.
    next_before_id: Option<i64>,
}

fn level_name(level: i16) -> &'static str {
    if level >= CRITICAL {
        "critical"
    } else if level >= ERROR {
        "error"
    } else if level >= WARNING {
        "warning"
    } else {
        "info"
    }
}

fn escape_like(text: &str) -> String {
    text.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_")
}

fn time_query(errors: &mut ValidationErrors, name: &str, raw: Option<&str>) -> Option<chrono::DateTime<chrono::Utc>> {
    match parse_lax(raw?) {
        Ok(at) => Some(at),
        Err(message) => {
            errors.push(&["query", name], "datetime_from_date_parsing", message);
            None
        }
    }
}

/// Newest first. `level` is a minimum; `since` and `until` apply to the last
/// occurrence.
async fn list_logs(State(state): State<AppState>, Admin(_): Admin, RawQuery(raw): RawQuery) -> ApiResult<Json<LogPageOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let level = one("level");
    if level.as_deref().is_some_and(|l| !matches!(l, "warning" | "error" | "critical")) {
        errors.push(&["query", "level"], "string_pattern_mismatch", "String should match pattern '^(warning|error|critical)$'");
    }
    let component = one("component");
    if component.as_ref().is_some_and(|c| c.chars().count() > 64) {
        errors.push(&["query", "component"], "string_too_long", "String should have at most 64 characters");
    }
    let q = one("q");
    if q.as_ref().is_some_and(|c| c.chars().count() > MAX_TEXT) {
        errors.push(&["query", "q"], "string_too_long", format!("String should have at most {MAX_TEXT} characters"));
    }
    let since = time_query(&mut errors, "since", one("since").as_deref());
    let until = time_query(&mut errors, "until", one("until").as_deref());
    let before_id = query_int(&mut errors, "before_id", one("before_id").as_deref());
    if before_id.is_some_and(|b| b < 1) {
        errors.push(&["query", "before_id"], "greater_than_equal", "Input should be greater than or equal to 1");
    }
    let limit = query_int(&mut errors, "limit", one("limit").as_deref());
    check_range(&mut errors, "limit", limit, 1, 200);
    errors.finish()?;
    let limit = limit.unwrap_or(50);

    let mut sql = QueryBuilder::new(
        "SELECT id, at, last_at, repeat_count, level, component, logger, message, traceback FROM log_entry WHERE true",
    );
    if let Some(level) = level.as_deref().filter(|l| !l.is_empty()) {
        let min = match level {
            "critical" => CRITICAL,
            "error" => ERROR,
            _ => WARNING,
        };
        sql.push(" AND level >= ").push_bind(min);
    }
    if let Some(component) = component.filter(|c| !c.is_empty()) {
        sql.push(" AND component = ").push_bind(component);
    }
    if let Some(q) = q.filter(|q| !q.is_empty()) {
        let like = format!("%{}%", escape_like(&q));
        sql.push(" AND (message ILIKE ").push_bind(like.clone()).push(" ESCAPE '\\' OR traceback ILIKE ");
        sql.push_bind(like).push(" ESCAPE '\\')");
    }
    if let Some(since) = since {
        sql.push(" AND last_at >= ").push_bind(since);
    }
    if let Some(until) = until {
        sql.push(" AND last_at <= ").push_bind(until);
    }
    if let Some(before) = before_id {
        sql.push(" AND id < ").push_bind(before);
    }
    sql.push(" ORDER BY id DESC LIMIT ").push_bind(limit + 1);
    let mut rows: Vec<Row> = sql.build_query_as().fetch_all(&state.pool).await?;
    let more = rows.len() as i64 > limit;
    rows.truncate(limit as usize);
    let next_before_id = if more { rows.last().map(|r| r.id) } else { None };
    Ok(Json(LogPageOut {
        items: rows
            .into_iter()
            .map(|r| LogOut {
                id: r.id,
                at: r.at,
                last_at: r.last_at,
                repeat_count: r.repeat_count,
                level: level_name(r.level),
                component: r.component,
                logger: r.logger,
                message: r.message,
                traceback: r.traceback,
            })
            .collect(),
        next_before_id,
    }))
}

async fn list_components(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<Vec<String>>> {
    let rows = sqlx::query_scalar("SELECT DISTINCT component FROM log_entry ORDER BY component")
        .fetch_all(&state.pool)
        .await?;
    Ok(Json(rows))
}

#[derive(Serialize)]
struct LogConfig {
    retention_days: i64,
    max_rows: i64,
}

async fn config(db: &mut PgConnection) -> sqlx::Result<LogConfig> {
    Ok(LogConfig {
        retention_days: settings::get(&mut *db, "logs.retention_days").await?.as_i64().unwrap_or(0),
        max_rows: settings::get(&mut *db, "logs.max_rows").await?.as_i64().unwrap_or(0),
    })
}

async fn get_log_config(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<LogConfig>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(config(&mut db).await?))
}

async fn put_log_config(State(state): State<AppState>, Admin(admin): Admin, body: Bytes) -> ApiResult<Json<LogConfig>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let days = pyval::required(&mut errors, &base, obj, "retention_days")
            .and_then(|v| pyval::int(&mut errors, &pyval::at(&base, "retention_days"), v, Some(1), Some(3650)));
        let rows = pyval::required(&mut errors, &base, obj, "max_rows")
            .and_then(|v| pyval::int(&mut errors, &pyval::at(&base, "max_rows"), v, Some(1000), Some(1_000_000)));
        if let (Some(retention_days), Some(max_rows)) = (days, rows) {
            parsed = Some(LogConfig { retention_days, max_rows });
        }
    }
    errors.finish()?;
    let Some(body) = parsed else { unreachable!("a valid body is a config") };

    let mut tx = state.pool.begin().await?;
    let before = config(&mut tx).await?;
    settings::set(&mut *tx, "logs.retention_days", &json!(body.retention_days), Some(admin.user.id)).await?;
    settings::set(&mut *tx, "logs.max_rows", &json!(body.max_rows), Some(admin.user.id)).await?;
    let as_map = |c: &LogConfig| -> Map<String, Value> {
        let mut m = Map::new();
        m.insert("retention_days".into(), json!(c.retention_days));
        m.insert("max_rows".into(), json!(c.max_rows));
        m
    };
    let changed = activity::changes(&as_map(&before), &as_map(&body), &[]);
    if !changed.is_empty() {
        activity::record(&mut tx, Some(&admin.user), "settings.logs_config", Target::site(), changed).await?;
    }
    tx.commit().await?;
    Ok(Json(body))
}
