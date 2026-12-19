//! Extension health (the Python core's `enc0re.ops`): what an extension last
//! reported about itself (docs/reference/contracts/extension-status.md).

use serde_json::Value;
use sqlx::PgConnection;

const MAX_DETAIL: usize = 500;
pub const STATES: [&str; 3] = ["ok", "degraded", "down"];
const DEFAULT_TTL: i64 = 300;
const MAX_TTL: i64 = 86400;

/// A refused status report, or a database error.
pub enum StatusError {
    Invalid(String),
    Db(sqlx::Error),
}

impl From<sqlx::Error> for StatusError {
    fn from(e: sqlx::Error) -> Self {
        Self::Db(e)
    }
}

fn invalid<T>(message: impl Into<String>) -> Result<T, StatusError> {
    Err(StatusError::Invalid(message.into()))
}

/// Store one report; returns (key, state). The caller holds the source's lock.
pub async fn record_status(db: &mut PgConnection, source_id: i64, body: &Value) -> Result<(String, String), StatusError> {
    let Value::Object(body) = body else { return invalid("The body must be a JSON object.") };
    let key = match body.get("key") {
        Some(Value::String(k)) if (1..=64).contains(&k.chars().count()) && k.is_ascii() => k.clone(),
        _ => return invalid("'key' must be a string of 1 to 64 ASCII characters."),
    };
    let label = match body.get("label") {
        Some(Value::String(l)) if (1..=80).contains(&l.trim().chars().count()) => l.trim().to_owned(),
        _ => return invalid("'label' must be a string of 1 to 80 characters."),
    };
    let state = match body.get("state").and_then(Value::as_str) {
        Some(s) if STATES.contains(&s) => s.to_owned(),
        _ => return invalid(format!("'state' must be one of {}.", STATES.join(", "))),
    };
    let detail = match body.get("detail") {
        None | Some(Value::Null) => None,
        Some(Value::String(d)) => Some(d.chars().take(MAX_DETAIL).collect::<String>()).filter(|d| !d.is_empty()),
        Some(_) => return invalid("'detail' must be a string."),
    };
    let ttl = match body.get("ttl_seconds") {
        None => DEFAULT_TTL,
        Some(Value::Number(n)) if n.as_i64().is_some_and(|t| (30..=MAX_TTL).contains(&t)) => n.as_i64().unwrap_or(0),
        Some(_) => return invalid(format!("'ttl_seconds' must be a whole number from 30 to {MAX_TTL}.")),
    };
    sqlx::query(
        "INSERT INTO extension_status (source_id, key, label, state, detail, ttl_seconds, reported_at) \
         VALUES ($1, $2, $3, $4, $5, $6, clock_timestamp()) \
         ON CONFLICT (source_id, key) DO UPDATE SET label = excluded.label, state = excluded.state, \
         detail = excluded.detail, ttl_seconds = excluded.ttl_seconds, reported_at = excluded.reported_at",
    )
    .bind(source_id)
    .bind(&key)
    .bind(&label)
    .bind(&state)
    .bind(&detail)
    .bind(ttl as i32)
    .execute(db)
    .await?;
    Ok((key, state))
}
