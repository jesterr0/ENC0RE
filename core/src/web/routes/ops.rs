//! Staff views of what extensions report, and the weekly points report's
//! schedule (the Python core's `enc0re.web.routes.ops`).

use axum::body::Bytes;
use axum::extract::State;
use axum::routing::get;
use axum::{Json, Router};
use chrono::{Duration, Utc};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::activity::{self, Target};
use crate::error::{ApiResult, ValidationErrors};
use crate::settings;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::pyval::{self, json_body, loc};
use crate::web::session::{Admin, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/settings/overview/extension-status", get(extension_status))
        .route("/settings/points-report", get(get_points_report).put(put_points_report))
}

#[derive(Serialize)]
struct ExtensionStatusOut {
    /// The source's or consumer's name and label.
    source: String,
    source_label: String,
    /// "source" or "consumer".
    kind: String,
    key: String,
    label: String,
    state: String,
    stale: bool,
    detail: Option<String>,
    reported_at: Ts,
}

type StatusRow = (String, String, String, String, String, String, Option<String>, i32, Ts);

async fn extension_status(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<ExtensionStatusOut>>> {
    let now = Utc::now();
    // A source's reports, then a consumer's under its label (or its name).
    let rows: Vec<StatusRow> = sqlx::query_as(
        "SELECT coalesce(rs.name, c.name), coalesce(rs.label, c.label, c.name), \
                CASE WHEN rs.id IS NULL THEN 'consumer' ELSE 'source' END, \
                e.key, e.label, e.state, e.detail, e.ttl_seconds, e.reported_at \
         FROM extension_status e \
         LEFT JOIN release_source rs ON rs.id = e.source_id \
         LEFT JOIN consumer c ON c.name = e.consumer \
         WHERE coalesce(rs.enabled, c.enabled) ORDER BY rs.id IS NULL, 1, e.label",
    )
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(
        rows.into_iter()
            .map(|(source, source_label, kind, key, label, state, detail, ttl, reported_at)| {
                // A report older than its TTL no longer says the thing is up.
                let stale = now - *reported_at > Duration::seconds(i64::from(ttl));
                ExtensionStatusOut {
                    source,
                    source_label,
                    kind,
                    key,
                    label,
                    state: if stale { "down".into() } else { state },
                    stale,
                    detail,
                    reported_at,
                }
            })
            .collect(),
    ))
}

#[derive(Serialize)]
struct PointsReport {
    enabled: bool,
    weekday: i64,
    hour: i64,
}

/// Python's `isinstance(v, int)`: booleans count.
fn py_int_value(value: Option<&Value>) -> Option<i64> {
    match value? {
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Number(n) => n.as_i64(),
        _ => None,
    }
}

/// The stored schedule, if it is one.
pub async fn report_config(db: &mut sqlx::PgConnection) -> sqlx::Result<Option<(i64, i64)>> {
    let raw = settings::get(db, "ops.points_report").await?;
    let Value::Object(raw) = raw else { return Ok(None) };
    Ok(match (py_int_value(raw.get("weekday")), py_int_value(raw.get("hour"))) {
        (Some(w), Some(h)) if (0..=6).contains(&w) && (0..=23).contains(&h) => Some((w, h)),
        _ => None,
    })
}

async fn get_points_report(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<PointsReport>> {
    let mut db = state.pool.acquire().await?;
    let config = report_config(&mut db).await?;
    let (weekday, hour) = config.unwrap_or((0, 9));
    Ok(Json(PointsReport { enabled: config.is_some(), weekday, hour }))
}

async fn put_points_report(
    State(state): State<AppState>,
    Admin(admin): Admin,
    body: Bytes,
) -> ApiResult<Json<PointsReport>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut report = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let enabled = pyval::required(&mut errors, &base, obj, "enabled")
            .and_then(|v| pyval::boolean(&mut errors, &pyval::at(&base, "enabled"), v));
        let weekday = match obj.get("weekday") {
            Some(v) => pyval::int(&mut errors, &pyval::at(&base, "weekday"), v, Some(0), Some(6)),
            None => Some(0),
        };
        let hour = match obj.get("hour") {
            Some(v) => pyval::int(&mut errors, &pyval::at(&base, "hour"), v, Some(0), Some(23)),
            None => Some(9),
        };
        if let (Some(enabled), Some(weekday), Some(hour)) = (enabled, weekday, hour) {
            report = Some(PointsReport { enabled, weekday, hour });
        }
    }
    errors.finish()?;
    let Some(report) = report else { unreachable!("a valid body is a report") };

    let stored = if report.enabled { json!({"weekday": report.weekday, "hour": report.hour}) } else { Value::Null };
    let mut tx = state.pool.begin().await?;
    settings::set(&mut *tx, "ops.points_report", &stored, Some(admin.user.id)).await?;
    // Changing the schedule restarts the clock: no report for a slot already gone.
    settings::set(&mut *tx, "ops.points_report_last", &Value::Null, Some(admin.user.id)).await?;
    let mut details = Map::new();
    details.insert("enabled".into(), json!(report.enabled));
    activity::record(&mut tx, Some(&admin.user), "settings.points_report", Target::site(), details).await?;
    tx.commit().await?;
    Ok(Json(report))
}
