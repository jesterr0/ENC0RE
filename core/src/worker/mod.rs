//! The background worker (the Python core's `enc0re.worker`). Core tasks run
//! in a fixed order on each pass; Settings shows each one's last result.
//!
//! Ported so far: the tasks below, run one at a time with
//! `enc0re worker --task <key>`. The polling loop, heartbeat and the other
//! tasks come with step 9 of core/PORTING.md.

use sqlx::PgPool;

use crate::claiming::{expire_due_claims, remind_expiring_claims};
use crate::matching::{queue, requests};
use crate::ops;

/// (key, label) in execution order, as Settings shows them.
pub const CORE_TASKS: &[(&str, &str)] = &[
    ("consumers", "Sync event consumers"),
    ("claim-expiry", "Expire claims and send reminders"),
    ("release-matching", "Match release sightings"),
    ("request-matching", "Match and update tracker requests"),
    ("event-delivery", "Deliver events"),
    ("contribution", "Refresh contribution standings"),
    ("points-report", "Send the weekly points report"),
    ("log-retention", "Remove old log entries"),
];

/// Run one task. Ok(Some(message)): it ran but reports a failure.
pub async fn run_task(pool: &PgPool, key: &str) -> anyhow::Result<Option<String>> {
    match key {
        "claim-expiry" => expire_claims(pool).await,
        "release-matching" => match_sightings(pool).await,
        "request-matching" => match_requests(pool).await,
        other if CORE_TASKS.iter().any(|(k, _)| *k == other) => {
            anyhow::bail!("the {other:?} task is not ported yet (core/PORTING.md)")
        }
        other => anyhow::bail!("no such core task: {other:?}"),
    }
}

/// Expire overdue claims, then remind owners of claims about to expire.
async fn expire_claims(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut tx = pool.begin().await?;
    let ids = expire_due_claims(&mut tx).await?;
    tx.commit().await?;
    if !ids.is_empty() {
        tracing::info!("expired {} claims: {ids:?}", ids.len());
    }
    let mut tx = pool.begin().await?;
    let reminded = remind_expiring_claims(&mut tx).await?;
    tx.commit().await?;
    if !reminded.is_empty() {
        tracing::info!("sent expiry reminders for {} claims: {reminded:?}", reminded.len());
    }
    Ok(None)
}

async fn match_sightings(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let stats = queue::process_pending(pool, queue::BATCH).await?;
    if stats.processed > 0 || stats.failed > 0 {
        tracing::info!("matched {} sightings ({} failed): {:?}", stats.processed, stats.failed, stats.reasons);
    }
    // Alert staff once the queue is drained, so a burst is one summary.
    if queue::caught_up(pool).await? {
        let alerted = ops::send_review_alerts(pool).await?;
        if alerted > 0 {
            tracing::info!("review alerts: {alerted} sightings");
        }
    }
    Ok((stats.failed > 0).then(|| format!("Failed to match {} sightings.", stats.failed)))
}

async fn match_requests(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let reasons = requests::process_pending_requests(pool).await?;
    if !reasons.is_empty() {
        tracing::info!("matched {} requests: {reasons:?}", reasons.values().sum::<usize>());
    }
    let mut tx = pool.begin().await?;
    let (cleared, marked) = requests::refresh_fulfilment(&mut tx).await?;
    tx.commit().await?;
    if cleared > 0 || marked > 0 {
        tracing::info!("requests: {marked} fulfilled, {cleared} reopened");
    }
    let mut tx = pool.begin().await?;
    let (sent, skipped) = requests::announce_opened(&mut tx).await?;
    tx.commit().await?;
    if sent > 0 || skipped > 0 {
        tracing::info!("requests: {sent} announced, {skipped} not announced");
    }
    let failed = reasons.get("failed").copied().unwrap_or(0);
    Ok((failed > 0).then(|| format!("Failed to match {failed} requests.")))
}
