//! Manager view of core worker activity (the Python core's
//! `enc0re.web.routes.worker_status`).

use axum::extract::State;
use axum::http::StatusCode;
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Duration, SubsecRound, Utc};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult};
use crate::time::{Ts, isoformat};
use crate::web::AppState;
use crate::web::extract::PathParams;
use crate::web::session::{Admin, Manager};
use crate::worker::CORE_TASKS;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/worker-status", get(worker_status))
        .route("/worker-status/tasks/{key}", post(request_core_task))
}

/// A worker without a heartbeat for this long is offline.
const HEARTBEAT_TIMEOUT: Duration = Duration::minutes(1);

#[derive(Serialize)]
struct TaskResult {
    finished_at: Ts,
    error: Option<String>,
}

#[derive(Serialize)]
struct CoreTaskOut {
    key: &'static str,
    label: &'static str,
    last_run: Option<TaskResult>,
    requested_at: Option<Ts>,
}

#[derive(Serialize)]
struct WorkerStatusOut {
    online: bool,
    heartbeat_at: Option<Ts>,
    last_pass_at: Option<Ts>,
    tasks: Vec<CoreTaskOut>,
}

fn worker_online(heartbeat: Option<&Ts>, now: DateTime<Utc>) -> bool {
    heartbeat.is_some_and(|h| now - **h < HEARTBEAT_TIMEOUT)
}

/// A time the worker stored as text (Python's `isoformat()`).
fn stored_time(value: Option<&Value>) -> Option<Ts> {
    let text = value?.as_str()?;
    DateTime::parse_from_rfc3339(text).ok().map(|dt| Ts(dt.with_timezone(&Utc)))
}

fn task_result(value: Option<&Value>) -> Option<TaskResult> {
    let obj = value?.as_object()?;
    Some(TaskResult {
        finished_at: stored_time(obj.get("finished_at"))?,
        error: obj.get("error").and_then(Value::as_str).map(str::to_owned),
    })
}

type JsonMap = sqlx::types::Json<Map<String, Value>>;
type StatusRow = (Option<Ts>, Option<Ts>, JsonMap, JsonMap);

async fn worker_status(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<WorkerStatusOut>> {
    let row: Option<StatusRow> =
        sqlx::query_as("SELECT heartbeat_at, last_pass_at, tasks, requests FROM worker_status WHERE id = 1")
            .fetch_optional(&state.pool)
            .await?;
    let (heartbeat, last_pass, results, requests) = match row {
        Some((h, l, t, r)) => (h, l, t.0, r.0),
        None => (None, None, Map::new(), Map::new()),
    };
    Ok(Json(WorkerStatusOut {
        online: worker_online(heartbeat.as_ref(), Utc::now()),
        heartbeat_at: heartbeat,
        last_pass_at: last_pass,
        tasks: CORE_TASKS
            .iter()
            .map(|(key, label)| CoreTaskOut {
                key,
                label,
                last_run: task_result(results.get(*key)),
                requested_at: stored_time(requests.get(*key)),
            })
            .collect(),
    }))
}

async fn request_core_task(
    State(state): State<AppState>,
    Admin(admin): Admin,
    PathParams(key): PathParams<String>,
) -> ApiResult<(StatusCode, Json<Value>)> {
    let Some((key, label)) = CORE_TASKS.iter().find(|(k, _)| *k == key) else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such core worker task."));
    };
    let mut tx = state.pool.begin().await?;
    let row: Option<(Option<Ts>, JsonMap)> =
        sqlx::query_as("SELECT heartbeat_at, requests FROM worker_status WHERE id = 1 FOR UPDATE")
            .fetch_optional(&mut *tx)
            .await?;
    // Microseconds, as the stored text and Python's clock have them.
    let now = Utc::now().trunc_subsecs(6);
    let Some((_, requests)) = row.filter(|(h, _)| worker_online(h.as_ref(), now)) else {
        return Err(ApiError::new(StatusCode::CONFLICT, "Core worker is offline."));
    };
    let requested_at = match stored_time(requests.0.get(*key)) {
        Some(at) => at,
        None => {
            let mut requests = requests.0;
            requests.insert((*key).to_owned(), Value::String(isoformat(&now)));
            sqlx::query("UPDATE worker_status SET requests = $1 WHERE id = 1")
                .bind(Value::Object(requests))
                .execute(&mut *tx)
                .await?;
            let mut details = Map::new();
            details.insert("task".into(), json!(label));
            activity::record(&mut tx, Some(&admin.user), "settings.core_task_requested", Target::site(), details).await?;
            tx.commit().await?;
            Ts(now)
        }
    };
    Ok((StatusCode::ACCEPTED, Json(json!({ "requested_at": requested_at }))))
}
