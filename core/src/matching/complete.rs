//! Completing a claim: one transaction, at most once (the Python core's
//! `enc0re.matching.complete`).
//!
//! The claim row is locked FOR UPDATE and only completed while active, so two
//! sightings racing for one claim serialise; the second sees `completed` and
//! stops. The state change, the claim event, the contribution entry and the
//! outbox event commit together.

use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::claiming::{self, CLAIM_COLUMNS, Claim, describe_claim, notify_owner};
use crate::contribution;
use crate::models::User;
use crate::outbox;

#[derive(Clone, Debug, sqlx::FromRow)]
pub struct ReleaseRef {
    pub id: i64,
    pub name: Option<String>,
    pub media_type: String,
    pub tmdb_id: i64,
    pub season_number: Option<i32>,
    pub variant_key: String,
}

impl ReleaseRef {
    pub async fn by_id(db: &mut PgConnection, id: i64) -> sqlx::Result<Option<Self>> {
        sqlx::query_as("SELECT id, name, media_type, tmdb_id, season_number, variant_key FROM release WHERE id = $1")
            .bind(id)
            .fetch_optional(db)
            .await
    }
}

#[derive(Clone, Debug, sqlx::FromRow)]
pub struct SightingRef {
    pub id: i64,
    pub source_id: i64,
    pub source_item_id: String,
    pub published_at: chrono::DateTime<chrono::Utc>,
    pub url: Option<String>,
}

pub struct Completion<'a> {
    /// automatic or manual.
    pub mode: &'a str,
    pub reason: Option<&'a str>,
    pub actor: Option<&'a User>,
    pub release: Option<&'a ReleaseRef>,
    pub sighting: Option<&'a SightingRef>,
}

async fn sections(db: &mut PgConnection, claim: &Claim, c: &Completion<'_>) -> sqlx::Result<Map<String, Value>> {
    let episode_count = match claim.season_number {
        Some(n) => contribution::episode_count(db, claim.tmdb_id, n).await?,
        None => None,
    };
    let sighting = match c.sighting {
        Some(s) => {
            let source: Option<String> = sqlx::query_scalar("SELECT name FROM release_source WHERE id = $1")
                .bind(s.source_id)
                .fetch_optional(&mut *db)
                .await?;
            json!({"id": s.id, "source": source, "source_item_id": s.source_item_id,
                   "published_at": outbox::iso(Some(&s.published_at)), "url": s.url})
        }
        None => Value::Null,
    };
    let mut out = Map::new();
    out.insert(
        "completion".into(),
        json!({"mode": c.mode, "reason": c.reason, "actor": c.actor.map(|a| a.username.clone()),
               "episode_count": episode_count}),
    );
    out.insert("release".into(), c.release.map_or(Value::Null, |r| json!({"id": r.id, "name": r.name})));
    out.insert("sighting".into(), sighting);
    Ok(out)
}

/// Complete an active claim. None when it is no longer active (or, for an
/// automatic completion, no longer the release's work).
pub async fn complete_claim(db: &mut PgConnection, claim_id: i64, c: Completion<'_>) -> sqlx::Result<Option<Claim>> {
    let claim: Option<Claim> = sqlx::query_as(&format!("SELECT {CLAIM_COLUMNS} FROM claim WHERE id = $1 FOR UPDATE"))
        .bind(claim_id)
        .fetch_optional(&mut *db)
        .await?;
    let Some(claim) = claim.filter(|c| c.state == "active") else { return Ok(None) };
    if c.mode == "automatic" {
        let same = c.release.is_some_and(|r| {
            (&claim.media_type, claim.tmdb_id, claim.season_number, &claim.variant_key)
                == (&r.media_type, r.tmdb_id, r.season_number, &r.variant_key)
        });
        if !same {
            return Ok(None);
        }
    }
    let claim: Claim = sqlx::query_as(&format!(
        "UPDATE claim SET completion_requested_at = NULL, completion_request_reason = NULL, \
         completion_request_url = NULL, state = 'completed', closed_at = now(), closed_by_id = $2, \
         close_reason = $3, completion_mode = $4, completed_release_id = $5, completed_sighting_id = $6 \
         WHERE id = $1 RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(claim.id)
    .bind(c.actor.map(|a| a.id))
    .bind(c.reason)
    .bind(c.mode)
    .bind(c.release.map(|r| r.id))
    .bind(c.sighting.map(|s| s.id))
    .fetch_one(&mut *db)
    .await?;
    claiming::event(db, &claim, "completed", c.actor.map(|a| a.id), c.reason).await?;
    // Contribution points commit with the completion (nothing when the module is off).
    contribution::award(db, &claim).await?;
    if let (Some(actor), "manual") = (c.actor, c.mode) {
        let message = format!("{} marked your claim on {} complete.", actor.username, describe_claim(db, &claim).await?);
        let message = match c.reason.filter(|r| !r.is_empty()) {
            Some(r) => format!("{message} Reason: {r}"),
            None => message,
        };
        notify_owner(db, &claim, Some(actor), "completed", "Claim completed", &message).await?;
    }
    let sections = sections(db, &claim, &c).await?;
    outbox::publish(db, &claim, "claim.completed", sections).await?;
    Ok(Some(claim))
}
