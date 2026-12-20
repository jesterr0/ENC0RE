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

/// Who sends a status report or log entries: a release source or a completion consumer.
#[derive(Clone, Copy, Debug)]
pub enum Reporter<'a> {
    Source(i64),
    Consumer(&'a str),
}

/// Store one report; returns (key, state). For a source, the caller holds its lock.
pub async fn record_status(db: &mut PgConnection, reporter: Reporter<'_>, body: &Value) -> Result<(String, String), StatusError> {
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
    let (owner, source_id, consumer) = match reporter {
        Reporter::Source(id) => ("source_id", Some(id), None),
        Reporter::Consumer(name) => ("consumer", None, Some(name)),
    };
    sqlx::query(&format!(
        "INSERT INTO extension_status (source_id, consumer, key, label, state, detail, ttl_seconds, reported_at) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, clock_timestamp()) \
         ON CONFLICT ({owner}, key) DO UPDATE SET label = excluded.label, state = excluded.state, \
         detail = excluded.detail, ttl_seconds = excluded.ttl_seconds, reported_at = excluded.reported_at",
    ))
    .bind(source_id)
    .bind(consumer)
    .bind(&key)
    .bind(&label)
    .bind(&state)
    .bind(&detail)
    .bind(ttl as i32)
    .execute(db)
    .await?;
    Ok((key, state))
}

// ---------------------------------------------------------------- review alerts

/// Up to this many new review items in one go are sent one by one; more become
/// one `ops.review_summary`.
const REVIEW_ALERT_LIMIT: usize = 5;

/// True when a consumer names `event_type`; nobody else needs the event.
pub async fn has_subscriber(db: &mut sqlx::PgConnection, event_type: &str) -> sqlx::Result<bool> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT consumer FROM consumer_subscription WHERE event_type = $1 LIMIT 1")
            .bind(event_type)
            .fetch_optional(db)
            .await?;
    Ok(found.is_some())
}

#[derive(sqlx::FromRow)]
struct Alert {
    id: i64,
    source_id: i64,
    raw_name: String,
    match_reason: Option<String>,
    match_detail: Option<String>,
    claim_id: Option<i64>,
}

fn counts<'a>(values: impl Iterator<Item = &'a str>) -> serde_json::Value {
    let mut out: std::collections::BTreeMap<&str, i64> = std::collections::BTreeMap::new();
    for v in values {
        *out.entry(v).or_default() += 1;
    }
    let mut sorted: Vec<(&str, i64)> = out.into_iter().collect();
    sorted.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(b.0)));
    serde_json::Value::Object(sorted.into_iter().map(|(k, v)| (k.to_owned(), v.into())).collect())
}

/// Tell staff about sightings that newly wait in review. Returns how many.
/// Each sighting is reported once per reason; a review-mode source's own queue
/// (`untrusted_source`) is not news. They are marked as reported even when no
/// consumer names the event.
pub async fn send_review_alerts(pool: &sqlx::PgPool) -> sqlx::Result<usize> {
    use serde_json::{Map, json};
    let mut tx = pool.begin().await?;
    let rows: Vec<Alert> = sqlx::query_as(
        "SELECT id, source_id, raw_name, match_reason, match_detail, claim_id FROM sighting \
         WHERE match_status = 'unresolved' AND match_reason <> 'untrusted_source' AND withdrawn_at IS NULL \
           AND review_alerted_reason IS DISTINCT FROM match_reason \
         ORDER BY id FOR UPDATE SKIP LOCKED",
    )
    .fetch_all(&mut *tx)
    .await?;
    if rows.is_empty() {
        return Ok(0);
    }
    let sources: std::collections::HashMap<i64, (String, String)> =
        sqlx::query_as::<_, (i64, String, String)>("SELECT id, name, label FROM release_source")
            .fetch_all(&mut *tx)
            .await?
            .into_iter()
            .map(|(id, name, label)| (id, (name, label)))
            .collect();
    let source = |id: i64| sources.get(&id).cloned().unwrap_or_default();
    if rows.len() <= REVIEW_ALERT_LIMIT {
        if has_subscriber(&mut tx, "ops.claim_review").await? {
            for s in &rows {
                let (name, label) = source(s.source_id);
                let mut sections = Map::new();
                sections.insert("review".into(), json!({"reason": s.match_reason, "detail": s.match_detail}));
                sections.insert(
                    "sighting".into(),
                    json!({"id": s.id, "source": name, "source_label": label, "name": s.raw_name}),
                );
                let claim = match s.claim_id {
                    Some(id) => crate::claiming::Claim::by_id(&mut tx, id).await?,
                    None => None,
                };
                if let Some(claim) = &claim {
                    sections.insert("claim".into(), crate::outbox::claim_section(&mut tx, claim).await?);
                }
                crate::outbox::publish_event(&mut tx, "ops.claim_review", claim.map(|c| c.id), sections).await?;
            }
        }
    } else if has_subscriber(&mut tx, "ops.review_summary").await? {
        let in_review: i64 = sqlx::query_scalar("SELECT count(*) FROM sighting WHERE match_status = 'unresolved'")
            .fetch_one(&mut *tx)
            .await?;
        let names: Vec<String> = rows.iter().map(|s| source(s.source_id).0).collect();
        let mut sections = Map::new();
        sections.insert(
            "summary".into(),
            json!({
                "new": rows.len(),
                "in_review": in_review,
                "reasons": counts(rows.iter().map(|s| s.match_reason.as_deref().unwrap_or(""))),
                "sources": counts(names.iter().map(String::as_str)),
                "examples": rows.iter().take(REVIEW_ALERT_LIMIT)
                    .map(|s| json!({"id": s.id, "name": s.raw_name, "reason": s.match_reason}))
                    .collect::<Vec<_>>(),
            }),
        );
        crate::outbox::publish_event(&mut tx, "ops.review_summary", None, sections).await?;
    }
    let ids: Vec<i64> = rows.iter().map(|s| s.id).collect();
    sqlx::query("UPDATE sighting SET review_alerted_reason = match_reason WHERE id = ANY($1)")
        .bind(&ids)
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(rows.len())
}

// ---------------------------------------------------------------- task errors

const MAX_TRACEBACK: usize = 4000;

/// One worker task's result on this pass, as the worker reports it.
pub struct TaskReport<'a> {
    pub key: &'a str,
    pub label: &'a str,
    pub error: Option<&'a str>,
    pub traceback: &'a str,
}

/// One `ops.error` for each worker task that started failing this pass. A task
/// that keeps failing is reported once; again after it succeeded in between.
/// `previous` is the stored results before this pass.
pub async fn report_task_errors(
    pool: &sqlx::PgPool,
    results: &[TaskReport<'_>],
    previous: &serde_json::Map<String, Value>,
) -> sqlx::Result<()> {
    use serde_json::{Map, json};
    let failed: Vec<&TaskReport> = results
        .iter()
        .filter(|r| r.error.is_some_and(|e| !e.is_empty()))
        .filter(|r| !previous.get(r.key).and_then(|p| p.get("error")).is_some_and(crate::settings::truthy))
        .collect();
    if failed.is_empty() {
        return Ok(());
    }
    let mut tx = pool.begin().await?;
    if !has_subscriber(&mut tx, "ops.error").await? {
        return Ok(());
    }
    for r in failed {
        // The last MAX_TRACEBACK characters, as Python's `[-n:]`.
        let count = r.traceback.chars().count();
        let tail: String = r.traceback.chars().skip(count.saturating_sub(MAX_TRACEBACK)).collect();
        let mut sections = Map::new();
        sections.insert(
            "error".into(),
            json!({
                "origin": "worker",
                "task": r.key,
                "label": r.label,
                "message": r.error,
                "traceback": if tail.is_empty() { Value::Null } else { Value::String(tail) },
            }),
        );
        crate::outbox::publish_event(&mut tx, "ops.error", None, sections).await?;
    }
    tx.commit().await
}

// ---------------------------------------------------------------- points report

/// The latest weekly slot (`weekday` 0 = Monday, `hour` UTC) at or before `now`.
fn last_slot(now: chrono::DateTime<chrono::Utc>, weekday: u32, hour: u32) -> chrono::DateTime<chrono::Utc> {
    use chrono::{Datelike, Duration, TimeZone, Timelike};
    let slot = now.with_hour(hour).and_then(|t| t.with_minute(0)).and_then(|t| t.with_second(0)).and_then(|t| t.with_nanosecond(0));
    let slot = slot.unwrap_or_else(|| chrono::Utc.from_utc_datetime(&now.naive_utc()));
    let back = (i64::from(slot.weekday().num_days_from_monday()) - i64::from(weekday)).rem_euclid(7);
    let slot = slot - Duration::days(back);
    if slot > now { slot - Duration::days(7) } else { slot }
}

/// The report's (weekday, hour), when the setting is valid.
async fn report_config(db: &mut PgConnection) -> sqlx::Result<Option<(u32, u32)>> {
    let raw = crate::settings::get(&mut *db, "ops.points_report").await?;
    // Python's isinstance(x, int) also accepts true/false.
    let int = |v: Option<&Value>| match v {
        Some(Value::Number(n)) => n.as_i64(),
        Some(Value::Bool(b)) => Some(i64::from(*b)),
        _ => None,
    };
    let (Some(weekday), Some(hour)) = (int(raw.get("weekday")), int(raw.get("hour"))) else { return Ok(None) };
    Ok(((0..=6).contains(&weekday) && (0..=23).contains(&hour)).then_some((weekday as u32, hour as u32)))
}

async fn points_report_payload(db: &mut PgConnection, now: chrono::DateTime<chrono::Utc>) -> sqlx::Result<Value> {
    use crate::outbox::iso;
    use serde_json::{Map, json};
    let members = crate::contribution::summaries(&mut *db, None, crate::time::Ts(now)).await?;
    // A JSON number as the contract documents it (10.0), however it was stored.
    let site_minimum = match crate::settings::get(&mut *db, "contribution.minimum").await? {
        Value::Number(n) => n.as_f64().map_or(Value::Null, |v| json!(v)),
        other => other,
    };
    let minimum = |m: &crate::contribution::Summary| match m.minimum {
        None => Value::Null,
        Some(_) if !m.label_minimum => site_minimum.clone(),
        Some(v) => json!(v),
    };
    let mut counts = Map::new();
    for m in &members {
        let n = counts.get(m.status).and_then(Value::as_i64).unwrap_or(0);
        counts.insert(m.status.to_owned(), json!(n + 1));
    }
    Ok(json!({
        "generated_at": iso(Some(&now)),
        "window_days": crate::settings::get(&mut *db, "contribution.window_days").await?,
        "minimum": site_minimum.clone(),
        "counts": counts,
        "members": members.iter().map(|m| json!({
            "member": m.username,
            "status": m.status,
            "active": m.active,
            "all_time": m.all_time,
            "falling": m.falling,
            "minimum": minimum(m),
            "exempt": m.exempt,
            "last_completion": iso(m.last_completion.as_deref()),
            "needs_value": m.needs_value,
        })).collect::<Vec<_>>(),
    }))
}

/// Publish the weekly `ops.points_report` once its slot has passed. Enabling
/// the report does not send one for a slot already gone: the first check only
/// starts the clock.
pub async fn send_points_report(pool: &sqlx::PgPool, now: chrono::DateTime<chrono::Utc>) -> sqlx::Result<()> {
    use crate::outbox::iso;
    let mut tx = pool.begin().await?;
    let Some((weekday, hour)) = report_config(&mut tx).await? else { return Ok(()) };
    if !crate::contribution::enabled(&mut tx).await? {
        return Ok(());
    }
    let last = crate::settings::get(&mut *tx, "ops.points_report_last").await?;
    let slot = last_slot(now, weekday, hour);
    if !last.is_null() {
        let last = last.as_str().and_then(|s| chrono::DateTime::parse_from_rfc3339(s).ok());
        if last.is_some_and(|l| l >= slot) {
            return Ok(());
        }
        if has_subscriber(&mut tx, "ops.points_report").await? {
            let mut sections = serde_json::Map::new();
            sections.insert("report".into(), points_report_payload(&mut tx, now).await?);
            crate::outbox::publish_event(&mut tx, "ops.points_report", None, sections).await?;
        }
    }
    crate::settings::set(&mut *tx, "ops.points_report_last", &iso(Some(&now)), None).await?;
    tx.commit().await
}

#[cfg(test)]
mod tests {
    use super::last_slot;
    use chrono::{TimeZone, Utc};

    #[test]
    fn last_slot_is_the_latest_weekly_slot_not_after_now() {
        // 2026-12-19 is a Saturday (weekday 5).
        let now = Utc.with_ymd_and_hms(2026, 12, 19, 10, 30, 0).unwrap();
        assert_eq!(last_slot(now, 5, 9), Utc.with_ymd_and_hms(2026, 12, 19, 9, 0, 0).unwrap());
        assert_eq!(last_slot(now, 5, 11), Utc.with_ymd_and_hms(2026, 12, 12, 11, 0, 0).unwrap());
        assert_eq!(last_slot(now, 0, 9), Utc.with_ymd_and_hms(2026, 12, 14, 9, 0, 0).unwrap());
        assert_eq!(last_slot(now, 6, 0), Utc.with_ymd_and_hms(2026, 12, 13, 0, 0, 0).unwrap());
    }
}
