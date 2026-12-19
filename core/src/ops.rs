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
