//! Writing consumer events (the Python core's `enc0re.outbox`).
//!
//! `publish` adds an `outbox_event` row in the caller's transaction, so an event
//! exists exactly when the change it describes commits. Consumers poll for
//! their events (`consumers.rs`, contract 2.0). Every claim event carries the
//! same `claim` object; each type adds its own section.

use chrono::{DateTime, NaiveDate, Utc};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::claiming::Claim;
use crate::time::isoformat;
use crate::version::EVENT_TYPES;

pub fn iso(value: Option<&DateTime<Utc>>) -> Value {
    value.map_or(Value::Null, |v| Value::String(isoformat(v)))
}

pub async fn username(db: &mut PgConnection, user_id: Option<i64>) -> sqlx::Result<Option<String>> {
    let Some(id) = user_id else { return Ok(None) };
    sqlx::query_scalar("SELECT username FROM app_user WHERE id = $1").bind(id).fetch_optional(db).await
}

/// The catalog's year: a movie's release year, a series' first air year.
pub async fn title_year(db: &mut PgConnection, media_type: &str, tmdb_id: i64) -> sqlx::Result<Option<i32>> {
    let date: Option<Option<NaiveDate>> =
        sqlx::query_scalar("SELECT release_date FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
            .bind(media_type)
            .bind(tmdb_id)
            .fetch_optional(db)
            .await?;
    Ok(date.flatten().map(|d| chrono::Datelike::year(&d)))
}

pub async fn claim_section(db: &mut PgConnection, claim: &Claim) -> sqlx::Result<Value> {
    Ok(json!({
        "id": claim.id,
        "member": username(db, Some(claim.member_id)).await?,
        "media_type": claim.media_type,
        "tmdb_id": claim.tmdb_id,
        "season_number": claim.season_number,
        "variant_key": claim.variant_key,
        "title": claim.title_snapshot,
        "year": title_year(db, &claim.media_type, claim.tmdb_id).await?,
        "created_at": iso(Some(&claim.created_at)),
        "expires_at": iso(claim.expires_at.as_ref()),
        "public_label": claim.public_label,
    }))
}

/// Add one event about `claim` with extra top-level sections.
pub async fn publish(
    db: &mut PgConnection,
    claim: &Claim,
    event_type: &str,
    sections: Map<String, Value>,
) -> sqlx::Result<()> {
    let mut all = Map::new();
    all.insert("claim".into(), claim_section(db, claim).await?);
    all.extend(sections);
    publish_event(db, event_type, Some(claim.id), all).await
}

/// Add one event of `event_type` with the given sections. `occurred_at` is the
/// transaction's time; the payload carries its own id.
pub async fn publish_event(
    db: &mut PgConnection,
    event_type: &str,
    claim_id: Option<i64>,
    sections: Map<String, Value>,
) -> sqlx::Result<()> {
    let version = EVENT_TYPES
        .iter()
        .find(|(name, _)| *name == event_type)
        .map(|(_, v)| *v)
        .unwrap_or_else(|| panic!("unknown event type {event_type:?}"));
    let now: DateTime<Utc> = sqlx::query_scalar("SELECT now()").fetch_one(&mut *db).await?;
    let mut payload = Map::new();
    payload.insert("type".into(), event_type.into());
    payload.insert("version".into(), version.into());
    payload.insert("occurred_at".into(), isoformat(&now).into());
    payload.extend(sections);
    sqlx::query(
        "INSERT INTO outbox_event (id, type, version, claim_id, payload) \
         SELECT u, $1, $2, $3, jsonb_build_object('event_id', u::text) || $4::jsonb \
         FROM gen_random_uuid() AS u",
    )
    .bind(event_type)
    .bind(version as i32)
    .bind(claim_id)
    .bind(Value::Object(payload))
    .execute(db)
    .await?;
    Ok(())
}
