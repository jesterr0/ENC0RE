//! Completion consumers, contract 2.0 (docs/reference/contracts/completion-event.md).
//!
//! A consumer is a separate program that polls the core with its bearer token.
//! A manager registers it with the event types it wants; each type's stream
//! starts when it is named (`consumer_subscription.first_seen_at`).
//!
//! Every event of a named type gets one `outbox_delivery` row per consumer
//! (fan-out). Fanning out compares every event against every row, so an event
//! whose transaction commits late is still picked up: there is no cursor to
//! skip it. `GET .../events` leases due rows, oldest event first, for
//! `LEASE_SECONDS` and counts an attempt; the consumer acknowledges each event
//! as delivered or failed. A lease that runs out makes the row due again, so
//! delivery is at least once. After `MAX_ATTEMPTS` the row is `failed` and a
//! manager can retry it from Releases -> Deliveries.

use std::collections::HashSet;

use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use uuid::Uuid;

use crate::auth::{sha256_hex, token_urlsafe};
use crate::ingest::contract::IngestError;
use crate::version::EVENT_TYPES;

pub const CONTRACTS: &[&str] = &["2.0", "2.1"];
pub const MAX_ATTEMPTS: i32 = 20;
pub const LEASE_SECONDS: i64 = 300;
pub const DEFAULT_LIMIT: i64 = 50;
pub const MAX_LIMIT: i64 = 100;
/// Event ids in one acknowledgement, delivered and failed together.
pub const MAX_ACKS: usize = 500;
pub const MAX_ACK_BYTES: usize = 256 * 1024;
pub const MAX_ERROR_CHARS: usize = 500;
/// A delivery whose last lease ran out without an answer.
pub const NO_ANSWER: &str = "No acknowledgement after the last attempt.";

/// The first retry waits 30 seconds, then doubles, capped at 6 hours (the
/// same formula as the SQL in `acknowledge`).
#[cfg_attr(not(test), allow(dead_code))]
pub fn retry_delay_seconds(attempts: i32) -> i64 {
    let exp = (attempts - 1).clamp(0, 20) as u32;
    (30i64 << exp).min(6 * 3600)
}

/// A fresh consumer token and its hash.
pub fn new_token() -> (String, String) {
    let token = format!("cc_{}", token_urlsafe(32));
    let hash = sha256_hex(&token);
    (token, hash)
}

pub fn known_event_type(name: &str) -> bool {
    EVENT_TYPES.iter().any(|(t, _)| *t == name)
}

/// `^[a-z0-9][a-z0-9-]{0,31}$`, as source names.
pub fn valid_name(name: &str) -> bool {
    let mut chars = name.chars();
    let lower = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit();
    chars.next().is_some_and(lower) && name.len() <= 32 && chars.all(|c| lower(c) || c == '-')
}

#[derive(Debug, Clone, sqlx::FromRow)]
pub struct Consumer {
    pub name: String,
    pub label: String,
    pub enabled: bool,
}

pub fn bad_token() -> IngestError {
    IngestError::new(401, "bad_token", "Missing or unknown consumer token.")
}

pub fn disabled() -> IngestError {
    IngestError::new(403, "consumer_disabled", "This consumer is disabled.")
}

pub async fn find(db: &mut PgConnection, token: &str) -> sqlx::Result<Option<Consumer>> {
    if token.is_empty() {
        return Ok(None);
    }
    sqlx::query_as("SELECT name, coalesce(label, name) AS label, enabled FROM consumer WHERE token_hash = $1")
        .bind(sha256_hex(token))
        .fetch_optional(db)
        .await
}

/// Event types the consumer names, in contract order.
pub async fn events_of(db: &mut PgConnection, name: &str) -> sqlx::Result<Vec<String>> {
    let named: Vec<String> =
        sqlx::query_scalar("SELECT event_type FROM consumer_subscription WHERE consumer = $1")
            .bind(name)
            .fetch_all(db)
            .await?;
    Ok(EVENT_TYPES
        .iter()
        .map(|(t, _)| (*t).to_owned())
        .filter(|t| named.contains(t))
        .chain(named.iter().filter(|t| !known_event_type(t)).cloned())
        .collect())
}

/// Start a stream for each newly named type; drop types no longer named.
pub async fn set_events(db: &mut PgConnection, name: &str, events: &[String]) -> sqlx::Result<()> {
    sqlx::query(
        "INSERT INTO consumer_subscription (consumer, event_type) SELECT $1, unnest($2::text[]) \
         ON CONFLICT DO NOTHING",
    )
    .bind(name)
    .bind(events)
    .execute(&mut *db)
    .await?;
    sqlx::query("DELETE FROM consumer_subscription WHERE consumer = $1 AND NOT (event_type = ANY($2))")
        .bind(name)
        .bind(events)
        .execute(db)
        .await?;
    Ok(())
}

/// Queue every event of a named type for the given consumer, or for every
/// enabled consumer. Idempotent.
pub async fn fan_out(db: &mut PgConnection, consumer: Option<&str>) -> sqlx::Result<u64> {
    Ok(sqlx::query(
        "INSERT INTO outbox_delivery (event_id, consumer) \
         SELECT e.id, s.consumer FROM outbox_event e \
         JOIN consumer_subscription s ON s.event_type = e.type AND e.created_at >= s.first_seen_at \
         JOIN consumer c ON c.name = s.consumer \
         WHERE c.enabled AND ($1::text IS NULL OR c.name = $1) \
         ON CONFLICT (event_id, consumer) DO NOTHING",
    )
    .bind(consumer)
    .execute(db)
    .await?
    .rows_affected())
}

/// Deliveries whose last lease ran out after the last attempt become `failed`.
pub async fn fail_unanswered(db: &mut PgConnection, consumer: Option<&str>) -> sqlx::Result<u64> {
    Ok(sqlx::query(
        "UPDATE outbox_delivery SET status = 'failed', last_error = $2 \
         WHERE status = 'pending' AND attempts >= $3 AND next_attempt_at <= now() \
           AND ($1::text IS NULL OR consumer = $1)",
    )
    .bind(consumer)
    .bind(NO_ANSWER)
    .bind(MAX_ATTEMPTS)
    .execute(db)
    .await?
    .rows_affected())
}

/// Lease up to `limit` due events, oldest first, and record the poll.
pub async fn lease(db: &mut PgConnection, consumer: &str, limit: i64) -> sqlx::Result<Vec<Value>> {
    fan_out(db, Some(consumer)).await?;
    fail_unanswered(db, Some(consumer)).await?;
    let mut rows: Vec<(DateTime<Utc>, i64, Value)> = sqlx::query_as(
        "WITH due AS ( \
             SELECT d.id FROM outbox_delivery d JOIN outbox_event e ON e.id = d.event_id \
             WHERE d.consumer = $1 AND d.status = 'pending' AND d.next_attempt_at <= now() \
             ORDER BY e.created_at, d.id LIMIT $2 \
             FOR UPDATE OF d SKIP LOCKED) \
         UPDATE outbox_delivery d SET attempts = d.attempts + 1, \
                next_attempt_at = now() + make_interval(secs => $3) \
         FROM due, outbox_event e WHERE d.id = due.id AND e.id = d.event_id \
         RETURNING e.created_at, d.id, e.payload",
    )
    .bind(consumer)
    .bind(limit)
    .bind(LEASE_SECONDS as f64)
    .fetch_all(&mut *db)
    .await?;
    sqlx::query("UPDATE consumer SET last_poll_at = now() WHERE name = $1")
        .bind(consumer)
        .execute(db)
        .await?;
    rows.sort_by_key(|r| (r.0, r.1));
    Ok(rows.into_iter().map(|(_, _, payload)| payload).collect())
}

#[derive(Debug, Default, PartialEq)]
pub struct Ack {
    pub delivered: Vec<Uuid>,
    pub failed: Vec<(Uuid, String)>,
}

/// Read `{"delivered": [event_id...], "failed": [{"event_id", "error"}...]}`.
pub fn parse_ack(body: &Value) -> Result<Ack, IngestError> {
    let mut errors: Vec<Value> = Vec::new();
    let mut err = |field: String, message: &str| errors.push(json!({"field": field, "message": message}));
    let Some(obj) = body.as_object() else {
        return Err(invalid(vec![json!({"field": "", "message": "The body must be an object."})]));
    };
    for key in obj.keys() {
        if key != "delivered" && key != "failed" {
            err(key.clone(), "Unknown field.");
        }
    }
    let mut ack = Ack::default();
    let mut seen: HashSet<Uuid> = HashSet::new();
    let mut id = |field: String, value: &Value, err: &mut dyn FnMut(String, &str)| -> Option<Uuid> {
        match value.as_str().map(Uuid::parse_str) {
            Some(Ok(u)) if seen.insert(u) => Some(u),
            Some(Ok(_)) => {
                err(field, "This event is acknowledged twice.");
                None
            }
            _ => {
                err(field, "Must be an event id (a UUID).");
                None
            }
        }
    };
    let list = |name: &str, err: &mut dyn FnMut(String, &str)| -> Vec<Value> {
        match obj.get(name) {
            None | Some(Value::Null) => Vec::new(),
            Some(Value::Array(items)) => items.clone(),
            Some(_) => {
                err(name.to_owned(), "Must be a list.");
                Vec::new()
            }
        }
    };
    let delivered = list("delivered", &mut err);
    let failed = list("failed", &mut err);
    if delivered.len() + failed.len() > MAX_ACKS {
        err(String::new(), &format!("At most {MAX_ACKS} events in one acknowledgement."));
    } else {
        for (i, value) in delivered.iter().enumerate() {
            if let Some(u) = id(format!("delivered.{i}"), value, &mut err) {
                ack.delivered.push(u);
            }
        }
        for (i, value) in failed.iter().enumerate() {
            let Some(item) = value.as_object() else {
                err(format!("failed.{i}"), "Must be an object with event_id and error.");
                continue;
            };
            for key in item.keys() {
                if key != "event_id" && key != "error" {
                    err(format!("failed.{i}.{key}"), "Unknown field.");
                }
            }
            let event = id(format!("failed.{i}.event_id"), item.get("event_id").unwrap_or(&Value::Null), &mut err);
            let error = match item.get("error") {
                Some(Value::String(s)) if !s.trim().is_empty() => Some(s.trim().chars().take(MAX_ERROR_CHARS).collect()),
                _ => {
                    err(format!("failed.{i}.error"), "Must be a non-empty string: what went wrong, for managers.");
                    None
                }
            };
            if let (Some(event), Some(error)) = (event, error) {
                ack.failed.push((event, error));
            }
        }
    }
    if errors.is_empty() { Ok(ack) } else { Err(invalid(errors)) }
}

fn invalid(errors: Vec<Value>) -> IngestError {
    IngestError::new(422, "invalid_ack", "The acknowledgement is not valid.").with("errors", errors)
}

#[derive(Debug, Default, Serialize, PartialEq)]
pub struct AckResult {
    pub delivered: usize,
    pub failed: usize,
    /// Event ids that are not waiting for this consumer: unknown, already
    /// delivered, or (for a failure) no longer pending. Not an error, so a
    /// repeated acknowledgement is safe.
    pub ignored: Vec<String>,
}

/// Record an acknowledgement. A delivered event that had already failed is
/// accepted: the consumer did deliver it.
pub async fn acknowledge(db: &mut PgConnection, consumer: &str, ack: &Ack) -> sqlx::Result<AckResult> {
    let mut result = AckResult::default();
    let done: Vec<Uuid> = sqlx::query_scalar(
        "UPDATE outbox_delivery SET status = 'delivered', delivered_at = now(), last_error = NULL \
         WHERE consumer = $1 AND event_id = ANY($2) AND status IN ('pending', 'failed') RETURNING event_id",
    )
    .bind(consumer)
    .bind(&ack.delivered)
    .fetch_all(&mut *db)
    .await?;
    result.delivered = done.len();
    result.ignored.extend(ack.delivered.iter().filter(|u| !done.contains(u)).map(Uuid::to_string));
    for (event, error) in &ack.failed {
        let hit: Option<i32> = sqlx::query_scalar(
            "UPDATE outbox_delivery SET last_error = $3, \
                    status = CASE WHEN attempts >= $4 THEN 'failed' ELSE 'pending' END, \
                    next_attempt_at = CASE WHEN attempts >= $4 THEN next_attempt_at \
                        ELSE now() + make_interval(secs => least(30 * power(2, least(greatest(attempts - 1, 0), 20)), 21600)) END \
             WHERE consumer = $1 AND event_id = $2 AND status = 'pending' RETURNING attempts",
        )
        .bind(consumer)
        .bind(event)
        .bind(error)
        .bind(MAX_ATTEMPTS)
        .fetch_optional(&mut *db)
        .await?;
        match hit {
            Some(_) => result.failed += 1,
            None => result.ignored.push(event.to_string()),
        }
    }
    if result.delivered > 0 {
        sqlx::query("UPDATE consumer SET last_success_at = now() WHERE name = $1").bind(consumer).execute(&mut *db).await?;
    }
    if result.failed > 0 {
        let last = &ack.failed.last().expect("failed is not empty").1;
        sqlx::query("UPDATE consumer SET last_error = $2, last_error_at = now() WHERE name = $1")
            .bind(consumer)
            .bind(last)
            .execute(&mut *db)
            .await?;
    }
    Ok(result)
}

/// The consumer as the consumer API describes it to itself.
pub async fn info(db: &mut PgConnection, consumer: &Consumer) -> sqlx::Result<Map<String, Value>> {
    let mut m = Map::new();
    m.insert("name".into(), json!(consumer.name));
    m.insert("label".into(), json!(consumer.label));
    m.insert("enabled".into(), json!(consumer.enabled));
    m.insert("events".into(), json!(events_of(db, &consumer.name).await?));
    m.insert("contracts".into(), json!(CONTRACTS));
    m.insert("lease_seconds".into(), json!(LEASE_SECONDS));
    Ok(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn delays_double_and_cap() {
        assert_eq!(retry_delay_seconds(1), 30);
        assert_eq!(retry_delay_seconds(2), 60);
        assert_eq!(retry_delay_seconds(10), 15360);
        assert_eq!(retry_delay_seconds(11), 6 * 3600);
        assert_eq!(retry_delay_seconds(40), 6 * 3600);
    }

    #[test]
    fn names() {
        assert!(valid_name("chat-bot"));
        assert!(!valid_name("Chat"));
        assert!(!valid_name("-a"));
        assert!(!valid_name(&"a".repeat(33)));
    }

    #[test]
    fn acks() {
        let a = "5b0c2f9e-8d0f-4c56-9d55-6a3a0f0f6b1e";
        let b = "0c7e3d6a-2f4b-4a51-9a60-3f3c1e2b9d10";
        let ack = parse_ack(&json!({"delivered": [a], "failed": [{"event_id": b, "error": " boom "}]})).unwrap();
        assert_eq!(ack.delivered, vec![Uuid::parse_str(a).unwrap()]);
        assert_eq!(ack.failed, vec![(Uuid::parse_str(b).unwrap(), "boom".to_owned())]);
        assert_eq!(parse_ack(&json!({})).unwrap(), Ack::default());

        let err = parse_ack(&json!({"delivered": [a, "x"], "failed": [{"event_id": a}], "extra": 1})).unwrap_err();
        assert_eq!(err.status, 422);
        assert_eq!(err.detail["code"], "invalid_ack");
        let fields: Vec<&str> = err.detail["errors"].as_array().unwrap().iter().map(|e| e["field"].as_str().unwrap()).collect();
        assert_eq!(fields, ["extra", "delivered.1", "failed.0.event_id", "failed.0.error"]);

        assert!(parse_ack(&json!([])).is_err());
        assert!(parse_ack(&json!({"delivered": "x"})).is_err());
        let many: Vec<String> = (0..=MAX_ACKS).map(|_| Uuid::new_v4().to_string()).collect();
        assert!(parse_ack(&json!({"delivered": many})).is_err());
    }
}
