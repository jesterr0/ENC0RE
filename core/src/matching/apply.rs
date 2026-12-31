//! Process one pending sighting: decide, record the release, complete the
//! claim (the Python core's `enc0re.matching.apply`).
//!
//! Everything happens in the caller's transaction. The sighting row is locked
//! FOR UPDATE SKIP LOCKED, so two workers never process the same sighting, and
//! one that is no longer pending is skipped.

use serde_json::Value;
use sqlx::PgConnection;

use super::complete::{Completion, ReleaseRef, SightingRef, complete_claim};
use super::decide::{Decision, Facts, Unit, decide};
use crate::variants::current_profile;

#[derive(sqlx::FromRow)]
struct Pending {
    id: i64,
    source_id: i64,
    source_item_id: String,
    raw_name: String,
    published_at: chrono::DateTime<chrono::Utc>,
    url: Option<String>,
    evidence: Value,
    external_ids: Value,
    confirmed_at: Option<chrono::DateTime<chrono::Utc>>,
    confirmed_by: Option<i64>,
    resolved_evidence: Option<Value>,
    release_id: Option<i64>,
}

/// Create or join the release. None when the name belongs to other work.
async fn record_release(db: &mut PgConnection, d: &Decision, s: &Pending) -> sqlx::Result<Option<i64>> {
    let unit = d.unit.as_ref().expect("a unit to record");
    let title = d.title.clone().unwrap_or_else(|| s.raw_name.clone());
    if let (true, Some(release_id)) = (d.move_release, d.release_id) {
        sqlx::query(
            "UPDATE release SET media_type = $2, tmdb_id = $3, season_number = $4, variant_key = $5, \
             title_snapshot = $6 WHERE id = $1",
        )
        .bind(release_id)
        .bind(&unit.media_type)
        .bind(unit.tmdb_id)
        .bind(unit.season_number)
        .bind(&unit.variant_key)
        .bind(&title)
        .execute(&mut *db)
        .await?;
    }
    if let Some(release_id) = d.release_id {
        // Join it. The release keeps its own name; no row means it has just been
        // removed, and the retry starts over.
        return sqlx::query_scalar(
            "UPDATE release SET published_at = least(published_at, $2) WHERE id = $1 RETURNING id",
        )
        .bind(release_id)
        .bind(s.published_at)
        .fetch_one(db)
        .await
        .map(Some);
    }
    let row: (i64, String, i64, Option<i32>, String) = sqlx::query_as(
        "INSERT INTO release AS r (media_type, tmdb_id, season_number, variant_key, title_snapshot, \
                                   name, name_key, group_tag, published_at) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) \
         ON CONFLICT (name_key) DO UPDATE SET published_at = least(r.published_at, excluded.published_at) \
         RETURNING id, media_type, tmdb_id, season_number, variant_key",
    )
    .bind(&unit.media_type)
    .bind(unit.tmdb_id)
    .bind(unit.season_number)
    .bind(&unit.variant_key)
    .bind(&title)
    .bind(&s.raw_name)
    .bind(&d.name_key)
    .bind(&d.evidence.group)
    .bind(s.published_at)
    .fetch_one(db)
    .await?;
    let found = Unit { media_type: row.1, tmdb_id: row.2, season_number: row.3, variant_key: row.4 };
    // A concurrent sighting may have bound this name to other work first.
    Ok((found == *unit).then_some(row.0))
}

/// Remove a release its last sighting has just left, so it stops counting.
/// Requests it fulfilled follow the sighting. One that completed a claim stays.
async fn remove_empty_release(db: &mut PgConnection, old: i64, new: Option<i64>) -> sqlx::Result<()> {
    // Lock it first: a sighting joining it right now either commits before the
    // check below or finds it gone and is retried.
    sqlx::query("SELECT id FROM release WHERE id = $1 FOR UPDATE").bind(old).execute(&mut *db).await?;
    let empty: bool = sqlx::query_scalar(
        "SELECT NOT EXISTS (SELECT 1 FROM sighting WHERE release_id = $1) \
         AND NOT EXISTS (SELECT 1 FROM claim WHERE completed_release_id = $1)",
    )
    .bind(old)
    .fetch_one(&mut *db)
    .await?;
    if !empty {
        return Ok(());
    }
    sqlx::query(
        "UPDATE tracker_request SET fulfilled_release_id = $2, \
         fulfilled_at = CASE WHEN $2::bigint IS NULL THEN NULL ELSE fulfilled_at END WHERE fulfilled_release_id = $1",
    )
    .bind(old)
    .bind(new)
    .execute(&mut *db)
    .await?;
    sqlx::query("DELETE FROM release WHERE id = $1").bind(old).execute(db).await?;
    Ok(())
}

async fn username(db: &mut PgConnection, id: Option<i64>) -> sqlx::Result<Option<String>> {
    crate::outbox::username(db, id).await
}

pub async fn process_sighting(db: &mut PgConnection, sighting_id: i64) -> sqlx::Result<Option<Decision>> {
    let sighting: Option<Pending> = sqlx::query_as(
        "SELECT id, source_id, source_item_id, raw_name, published_at, url, evidence, external_ids, \
                confirmed_at, confirmed_by, resolved_evidence, release_id \
         FROM sighting WHERE id = $1 AND match_status = 'pending' AND withdrawn_at IS NULL \
         FOR UPDATE SKIP LOCKED",
    )
    .bind(sighting_id)
    .fetch_optional(&mut *db)
    .await?;
    let Some(s) = sighting else { return Ok(None) };
    let (source_mode, source_enabled, source_label): (String, bool, String) =
        sqlx::query_as("SELECT mode, enabled, label FROM release_source WHERE id = $1")
            .bind(s.source_id)
            .fetch_one(&mut *db)
            .await?;
    // A confirmed sighting is trusted; a disabled trusted source's queue no
    // longer completes on its own.
    let mode = if s.confirmed_at.is_some() {
        "trusted".to_owned()
    } else if source_mode == "trusted" && !source_enabled {
        "review".to_owned()
    } else {
        source_mode
    };
    let confirmer = username(db, s.confirmed_by).await?;
    let resolved_by = s.resolved_evidence.as_ref().and_then(|r| r.get("by")).and_then(Value::as_i64);
    let resolver = username(db, resolved_by).await?;
    let profile = current_profile(db).await?;
    let facts = Facts {
        sighting_id: Some(s.id),
        raw_name: s.raw_name.clone(),
        published_at: s.published_at,
        evidence: s.evidence.clone(),
        external_ids: s.external_ids.clone(),
        mode: mode.clone(),
        resolved: s.resolved_evidence.clone(),
    };
    let mut decision = decide(db, &facts, &profile).await?;

    let mut release_id = None;
    // A review-mode sighting records nothing until a manager confirms it.
    if decision.unit.is_some() && !matches!(decision.reason, "release_conflict" | "untrusted_source") {
        release_id = record_release(db, &decision, &s).await?;
        if release_id.is_none() {
            decision.status = if mode == "observe" { "ignored" } else { "unresolved" };
            decision.reason = "release_conflict";
            decision.claim_id = None;
        }
    }

    if decision.complete() {
        let by = match (&resolver, &confirmer) {
            (Some(r), _) => format!(", resolved by {r}."),
            (None, Some(c)) => format!(", confirmed by {c}."),
            _ => ".".to_owned(),
        };
        let reason = format!("Matched {} from {source_label}{by}", s.raw_name);
        let release = match release_id {
            Some(id) => ReleaseRef::by_id(db, id).await?,
            None => None,
        };
        let sighting = SightingRef {
            id: s.id,
            source_id: s.source_id,
            source_item_id: s.source_item_id.clone(),
            published_at: s.published_at,
            url: s.url.clone(),
        };
        let completion = Completion {
            mode: "automatic",
            reason: Some(&reason),
            actor: None,
            release: release.as_ref(),
            sighting: Some(&sighting),
        };
        let claim_id = decision.claim_id.expect("a claim to complete");
        if complete_claim(db, claim_id, completion).await?.is_none() {
            // Closed or changed to a different unit since decide() looked.
            decision.reason = "claim_closed";
        }
    }

    sqlx::query(
        "UPDATE sighting SET match_status = $2, match_reason = $3, match_detail = $4, parsed = $5, \
         release_id = $6, claim_id = $7, matched_at = now(), last_error = NULL WHERE id = $1",
    )
    .bind(s.id)
    .bind(decision.status)
    .bind(decision.reason)
    .bind(&decision.detail)
    .bind(decision.evidence.to_json())
    .bind(release_id)
    .bind(decision.claim_id)
    .execute(&mut *db)
    .await?;
    // It moved to another release, or its corrected name says it was never one
    // of ours. Other outcomes (review, a variant no longer claimed) say nothing
    // about the release, so it stays as it was.
    if let Some(old) = s.release_id.filter(|old| Some(*old) != release_id)
        && (release_id.is_some() || matches!(decision.reason, "not_our_group" | "episode")) {
        remove_empty_release(db, old, release_id).await?;
    }
    // Staff hear about it from ops::send_review_alerts once matching has caught up.
    Ok(Some(decision))
}
