//! The background worker (the Python core's `enc0re.worker`). Core tasks run
//! in a fixed order on each pass; Settings shows each one's last result. A
//! manager can ask for one task between passes. After the pass the catalog is
//! refreshed when it is due.
//!
//! Consumers poll the core for their events (contract 2.0, `consumers.rs`).
//! `consumers` fails deliveries whose last lease ran out unanswered;
//! `event-delivery` queues the pass's new events for every enabled consumer,
//! so Releases -> Deliveries counts them before a consumer next polls.

pub mod status;

use std::time::Duration;

use chrono::Utc;
use serde_json::{Map, Value};
use sqlx::PgPool;
use tokio::sync::watch;
use tokio::time::Instant;

use crate::catalog::sync;
use crate::claiming::{expire_due_claims, remind_expiring_claims};
use crate::config::Config;
use crate::matching::{queue, requests};
use crate::time::Ts;
use crate::{consumers, contribution, logs, ops};
use status::TaskResult;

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

/// The Python function behind each task, as its failures are logged.
fn job_name(key: &str) -> &'static str {
    match key {
        "consumers" => "ensure_consumers",
        "claim-expiry" => "expire_claims",
        "release-matching" => "match_sightings",
        "request-matching" => "match_requests",
        "event-delivery" => "deliver_events",
        "contribution" => "refresh_contribution",
        "points-report" => "send_points_report",
        "log-retention" => "prune_logs",
        _ => "task",
    }
}

/// Run one task. Ok(Some(message)): it ran but reports a failure.
pub async fn run_task(pool: &PgPool, key: &str) -> anyhow::Result<Option<String>> {
    match key {
        "consumers" => sync_consumers(pool).await,
        "event-delivery" => queue_events(pool).await,
        "claim-expiry" => expire_claims(pool).await,
        "release-matching" => match_sightings(pool).await,
        "request-matching" => match_requests(pool).await,
        "contribution" => refresh_contribution(pool).await,
        "points-report" => {
            ops::send_points_report(pool, Utc::now()).await?;
            Ok(None)
        }
        "log-retention" => prune_logs(pool).await,
        other => anyhow::bail!("no such core task: {other:?}"),
    }
}

/// Python's exception class name, as far as an error says.
fn error_name(err: &anyhow::Error) -> &'static str {
    match err.downcast_ref::<sqlx::Error>() {
        Some(sqlx::Error::Database(_)) => "DatabaseError",
        Some(sqlx::Error::PoolTimedOut) => "TimeoutError",
        Some(_) => "OperationalError",
        None => "Error",
    }
}

/// Run a task, turning a failure into its stored result. Returns the result
/// and, for a failure, its details for the `ops.error` event.
async fn run_recorded(pool: &PgPool, key: &str) -> (TaskResult, String) {
    let (error, traceback) = match run_task(pool, key).await {
        Ok(message) => (message, String::new()),
        Err(err) => {
            tracing::error!(target: "enc0re.worker", "{} failed: {err:#}", job_name(key));
            (Some(format!("{}. See the worker log for details.", error_name(&err))), format!("{err:?}"))
        }
    };
    (TaskResult { finished_at: Utc::now(), error }, traceback)
}

/// Run the tasks a manager asked for, in pass order, recording each at once.
async fn run_requested_tasks(pool: &PgPool, stop: &watch::Receiver<bool>) -> sqlx::Result<()> {
    let requests = status::pending_requests(pool).await?;
    if requests.is_empty() {
        return Ok(());
    }
    for (key, _) in CORE_TASKS {
        if *stop.borrow() {
            break;
        }
        if requests.contains_key(*key) {
            let (result, _) = run_recorded(pool, key).await;
            status::record_results(pool, &[(key, result)], &requests, false).await;
        }
    }
    Ok(())
}

/// One pass: every task, then a catalog refresh when due.
pub async fn run_once(pool: &PgPool, config: &Config) -> anyhow::Result<()> {
    let requests = status::pending_requests(pool).await?;
    let previous: Map<String, Value> = status::previous_results(pool).await?;
    let mut results = Vec::with_capacity(CORE_TASKS.len());
    let mut tracebacks = Vec::with_capacity(CORE_TASKS.len());
    for (key, _) in CORE_TASKS {
        let (result, traceback) = run_recorded(pool, key).await;
        results.push((*key, result));
        tracebacks.push(traceback);
    }
    let reports: Vec<ops::TaskReport> = CORE_TASKS
        .iter()
        .zip(&results)
        .zip(&tracebacks)
        .map(|(((key, label), (_, result)), traceback)| ops::TaskReport {
            key,
            label,
            error: result.error.as_deref(),
            traceback,
        })
        .collect();
    if let Err(err) = ops::report_task_errors(pool, &reports, &previous).await {
        tracing::error!(target: "enc0re.worker", "could not report worker errors: {err}");
    }
    status::record_results(pool, &results, &requests, true).await;
    if config.catalog_database_url.is_empty() {
        return Ok(());
    }
    let mut db = pool.acquire().await?;
    if !sync::refresh_due(&mut db, Utc::now()).await? {
        return Ok(());
    }
    drop(db);
    match sync::refresh_catalog(&config.database_url, &config.catalog_database_url).await {
        Ok(Some(stats)) => tracing::info!(
            target: "enc0re.worker",
            "catalog refreshed: {{'titles': {}, 'seasons': {}, 'seconds': {:?}}}",
            stats.titles,
            stats.seasons,
            stats.seconds
        ),
        Ok(None) => {}
        Err(err) => tracing::error!(target: "enc0re.worker", "catalog refresh failed; previous catalog kept: {err:#}"),
    }
    Ok(())
}

/// Run passes every `worker_poll_seconds` until SIGINT or SIGTERM, with a
/// heartbeat alongside, and answer manager requests in between.
pub async fn run_forever(pool: PgPool, config: Config) {
    let (stop_tx, stop) = watch::channel(false);
    tokio::spawn(async move {
        crate::web::shutdown_signal().await;
        let _ = stop_tx.send(true);
    });
    tracing::info!(target: "enc0re.worker", "worker started (poll every {:?}s)", config.worker_poll_seconds);
    if config.catalog_database_url.is_empty() {
        tracing::warn!(target: "enc0re.worker", "ENC0RE_CATALOG_DATABASE_URL is not set; catalog refresh disabled");
    }
    let heartbeat = tokio::spawn(status::heartbeat_loop(pool.clone(), stop.clone()));
    let poll = Duration::from_secs_f64(config.worker_poll_seconds);
    let mut stop_wait = stop.clone();
    'passes: while !*stop.borrow() {
        if let Err(err) = run_once(&pool, &config).await {
            tracing::error!(target: "enc0re.worker", "worker iteration failed: {err:#}");
        }
        let next_pass = Instant::now() + poll;
        loop {
            let remaining = next_pass.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                break;
            }
            if let Ok(changed) = tokio::time::timeout(remaining.min(Duration::from_secs(1)), stop_wait.changed()).await
                && (changed.is_err() || *stop_wait.borrow())
            {
                break 'passes;
            }
            if Instant::now() >= next_pass {
                break;
            }
            if let Err(err) = run_requested_tasks(&pool, &stop).await {
                tracing::error!(target: "enc0re.worker", "could not process core worker requests: {err}");
            }
        }
    }
    let _ = heartbeat.await;
    tracing::info!(target: "enc0re.worker", "worker stopped");
}

async fn refresh_contribution(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut tx = pool.begin().await?;
    let changes = contribution::refresh_standings(&mut tx, Ts::now()).await?;
    tx.commit().await?;
    if changes > 0 {
        tracing::info!(target: "enc0re.worker", "contribution standings changed for {changes} members");
    }
    Ok(None)
}

async fn sync_consumers(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut db = pool.acquire().await?;
    let failed = consumers::fail_unanswered(&mut db, None).await?;
    if failed > 0 {
        tracing::warn!(target: "enc0re.events", "{failed} deliveries failed: no acknowledgement after the last attempt");
    }
    Ok(None)
}

async fn queue_events(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut db = pool.acquire().await?;
    consumers::fan_out(&mut db, None).await?;
    Ok(None)
}

async fn prune_logs(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut tx = pool.begin().await?;
    let removed = logs::prune(&mut tx, Utc::now()).await?;
    tx.commit().await?;
    if removed > 0 {
        tracing::info!(target: "enc0re.worker", "removed {removed} old log entries");
    }
    Ok(None)
}

/// Expire overdue claims, then remind owners of claims about to expire.
async fn expire_claims(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let mut tx = pool.begin().await?;
    let ids = expire_due_claims(&mut tx).await?;
    tx.commit().await?;
    if !ids.is_empty() {
        tracing::info!(target: "enc0re.worker", "expired {} claims: {ids:?}", ids.len());
    }
    let mut tx = pool.begin().await?;
    let reminded = remind_expiring_claims(&mut tx).await?;
    tx.commit().await?;
    if !reminded.is_empty() {
        tracing::info!(target: "enc0re.worker", "sent expiry reminders for {} claims: {reminded:?}", reminded.len());
    }
    Ok(None)
}

async fn match_sightings(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let requeued = queue::requeue_newly_claimed(pool).await?;
    if requeued > 0 {
        tracing::info!(target: "enc0re.worker", "matching {requeued} sightings again: their work is claimed now");
    }
    let stats = queue::process_pending(pool, queue::BATCH).await?;
    if stats.processed > 0 || stats.failed > 0 {
        tracing::info!(target: "enc0re.worker", "matched {} sightings ({} failed): {:?}", stats.processed, stats.failed, stats.reasons);
    }
    // Alert staff once the queue is drained, so a burst is one summary.
    if queue::caught_up(pool).await? {
        let alerted = ops::send_review_alerts(pool).await?;
        if alerted > 0 {
            tracing::info!(target: "enc0re.worker", "review alerts: {alerted} sightings");
        }
    }
    Ok((stats.failed > 0).then(|| format!("Failed to match {} sightings.", stats.failed)))
}

async fn match_requests(pool: &PgPool) -> anyhow::Result<Option<String>> {
    let reasons = requests::process_pending_requests(pool).await?;
    if !reasons.is_empty() {
        tracing::info!(target: "enc0re.worker", "matched {} requests: {reasons:?}", reasons.values().sum::<usize>());
    }
    let mut tx = pool.begin().await?;
    let (cleared, marked) = requests::refresh_fulfilment(&mut tx).await?;
    tx.commit().await?;
    if cleared > 0 || marked > 0 {
        tracing::info!(target: "enc0re.worker", "requests: {marked} fulfilled, {cleared} reopened");
    }
    let mut tx = pool.begin().await?;
    let (sent, skipped) = requests::announce_opened(&mut tx).await?;
    tx.commit().await?;
    if sent > 0 || skipped > 0 {
        tracing::info!(target: "enc0re.worker", "requests: {sent} announced, {skipped} not announced");
    }
    let failed = reasons.get("failed").copied().unwrap_or(0);
    Ok((failed > 0).then(|| format!("Failed to match {failed} requests.")))
}
