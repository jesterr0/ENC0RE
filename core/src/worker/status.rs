//! Worker telemetry, written apart from the jobs' transactions (the Python
//! core's `enc0re.worker.status`). Settings reads it through
//! `routes/worker_status.rs`.

use std::time::Duration;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use sqlx::PgPool;
use tokio::sync::watch;

use crate::time::pydantic;

pub const HEARTBEAT_INTERVAL: Duration = Duration::from_secs(15);

/// One task's outcome on a pass.
pub struct TaskResult {
    pub finished_at: DateTime<Utc>,
    pub error: Option<String>,
}

impl TaskResult {
    /// pydantic's `model_dump(mode="json")`, as the Python worker stores it.
    fn to_json(&self) -> Value {
        json!({"finished_at": pydantic(&self.finished_at), "error": self.error})
    }
}

type JsonMap = sqlx::types::Json<Map<String, Value>>;

pub async fn report_heartbeat(pool: &PgPool) -> sqlx::Result<()> {
    sqlx::query(
        "INSERT INTO worker_status (id, heartbeat_at) VALUES (1, now()) \
         ON CONFLICT (id) DO UPDATE SET heartbeat_at = greatest(worker_status.heartbeat_at, excluded.heartbeat_at)",
    )
    .execute(pool)
    .await?;
    Ok(())
}

/// Report a heartbeat until `stop` turns true, even while a long task runs.
pub async fn heartbeat_loop(pool: PgPool, mut stop: watch::Receiver<bool>) {
    while !*stop.borrow() {
        if let Err(err) = report_heartbeat(&pool).await {
            tracing::error!(target: "enc0re.worker", "could not record worker heartbeat: {err}");
        }
        let _ = tokio::time::timeout(HEARTBEAT_INTERVAL, stop.changed()).await;
    }
}

async fn column(pool: &PgPool, sql: &str) -> sqlx::Result<Map<String, Value>> {
    let value: Option<JsonMap> = sqlx::query_scalar(sql).fetch_optional(pool).await?;
    Ok(value.map(|v| v.0).unwrap_or_default())
}

/// Tasks a manager asked for: key -> the time asked, as stored.
pub async fn pending_requests(pool: &PgPool) -> sqlx::Result<Map<String, Value>> {
    column(pool, "SELECT requests FROM worker_status WHERE id = 1").await
}

/// The stored results before this pass.
pub async fn previous_results(pool: &PgPool) -> sqlx::Result<Map<String, Value>> {
    column(pool, "SELECT tasks FROM worker_status WHERE id = 1").await
}

fn stored_finished_at(value: &Value) -> Option<DateTime<Utc>> {
    let text = value.get("finished_at")?.as_str()?;
    DateTime::parse_from_rfc3339(text).ok().map(|t| t.with_timezone(&Utc))
}

/// Store results, keeping a newer one another worker wrote, and clear each
/// request this pass answered (one asked again meanwhile stays).
pub async fn record_results(
    pool: &PgPool,
    tasks: &[(&str, TaskResult)],
    requests: &Map<String, Value>,
    core_pass: bool,
) {
    if let Err(err) = try_record(pool, tasks, requests, core_pass).await {
        tracing::error!(target: "enc0re.worker", "could not record core worker results: {err}");
    }
}

async fn try_record(
    pool: &PgPool,
    tasks: &[(&str, TaskResult)],
    requests: &Map<String, Value>,
    core_pass: bool,
) -> sqlx::Result<()> {
    let finished_at = Utc::now();
    let mut tx = pool.begin().await?;
    sqlx::query("INSERT INTO worker_status (id) VALUES (1) ON CONFLICT DO NOTHING").execute(&mut *tx).await?;
    let (results, pending, last_pass): (JsonMap, JsonMap, Option<DateTime<Utc>>) =
        sqlx::query_as("SELECT tasks, requests, last_pass_at FROM worker_status WHERE id = 1 FOR UPDATE")
            .fetch_one(&mut *tx)
            .await?;
    let (mut results, mut pending) = (results.0, pending.0);
    for (key, result) in tasks {
        let newer = results
            .get(*key)
            .is_none_or(|previous| stored_finished_at(previous).is_none_or(|at| at < result.finished_at));
        if newer {
            results.insert((*key).to_owned(), result.to_json());
        }
        if let Some(asked) = requests.get(*key)
            && pending.get(*key) == Some(asked)
        {
            pending.remove(*key);
        }
    }
    let last_pass = if core_pass && last_pass.is_none_or(|at| at < finished_at) { Some(finished_at) } else { last_pass };
    sqlx::query("UPDATE worker_status SET tasks = $1, requests = $2, last_pass_at = $3 WHERE id = 1")
        .bind(Value::Object(results))
        .bind(Value::Object(pending))
        .bind(last_pass)
        .execute(&mut *tx)
        .await?;
    tx.commit().await
}
