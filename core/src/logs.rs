//! Stored log entries (the Python core's `enc0re.logs`): redaction, folding a
//! repeated entry into its first row, retention, and entries that extensions
//! report (docs/reference/contracts/release-source.md, "Log reports").
//!
//! Levels are Python's logging numbers: 30 warning, 40 error, 50 critical.

use std::collections::HashMap;
use std::sync::LazyLock;

use chrono::{DateTime, Duration, FixedOffset, NaiveDate, NaiveTime, TimeZone, Utc};
use regex::Regex;
use serde_json::Value;
use sqlx::PgConnection;

use crate::ops::Reporter;
use crate::settings;

pub const MESSAGE_LIMIT: usize = 4_000;
pub const TRACEBACK_LIMIT: usize = 16_000;
pub const COLLAPSE_SECONDS: i64 = 60;

pub const WARNING: i16 = 30;
pub const ERROR: i16 = 40;
pub const CRITICAL: i16 = 50;

const REDACTED: &str = "[redacted]";

static PATTERNS: LazyLock<Vec<(Regex, String)>> = LazyLock::new(|| {
    [
        // Source tokens (cs_...) and personal API tokens (pt_...).
        (r"\b(cs|pt)_[A-Za-z0-9_-]{16,}", format!("${{1}}_{REDACTED}")),
        // Headers and cookies, to the end of the line.
        (r"\b(authorization|proxy-authorization|cookie|set-cookie)(\s*[:=]\s*)[^\r\n]+", format!("${{1}}${{2}}{REDACTED}")),
        (r"\bbearer\s+[A-Za-z0-9._~+/=-]{8,}", format!("Bearer {REDACTED}")),
        // user:password@ in a URL.
        (r"(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", format!("${{1}}{REDACTED}@")),
        // Webhook URLs carry their secret in the path.
        (r"((?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/)\S+", format!("${{1}}{REDACTED}")),
        // Secrets in a query string.
        (
            r#"([?&](?:token|key|secret|password|api_key|apikey|access_token|sig|signature)=)[^&\s"']+"#,
            format!("${{1}}{REDACTED}"),
        ),
        // password=..., "token": "...", secret: ...
        (
            r#"\b(password|passwd|secret|token|api[_-]?key|csrf[_-]?token)("?'?\s*[:=]\s*"?'?)[^\s,;"'&})]+"#,
            format!("${{1}}${{2}}{REDACTED}"),
        ),
        // Invite, reset and access links hold a bearer credential in the path.
        (r"(/(?:reset|join|invite|invites|accept|links)/)[A-Za-z0-9_-]{16,}", format!("${{1}}{REDACTED}")),
    ]
    .into_iter()
    .map(|(pattern, replacement)| (Regex::new(&format!("(?i){pattern}")).expect("redaction pattern"), replacement))
    .collect()
});

static DIGITS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\d+").expect("digits"));

pub fn redact(text: &str) -> String {
    let mut out = text.to_owned();
    for (pattern, replacement) in PATTERNS.iter() {
        out = pattern.replace_all(&out, replacement.as_str()).into_owned();
    }
    out
}

fn clip(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_owned();
    }
    let mut out: String = text.chars().take(limit - 1).collect();
    out.push('…');
    out
}

fn prefix(text: &str, n: usize) -> String {
    text.chars().take(n).collect()
}

/// Numbers (ids, counts) are ignored when deciding two entries are the same.
fn normal(message: &str) -> String {
    DIGITS.replace_all(message, "").into_owned()
}

/// (component, logger, level, message without numbers).
type EntryKey = (String, String, i16, String);

pub struct Entry {
    pub at: DateTime<Utc>,
    pub level: i16,
    pub component: String,
    pub logger: String,
    pub message: String,
    pub traceback: Option<String>,
    pub source_id: Option<i64>,
    pub consumer: Option<String>,
}

impl Entry {
    /// Redacted and truncated, the same for core records and ingested ones.
    pub fn new(
        at: DateTime<Utc>,
        level: i16,
        component: &str,
        logger: &str,
        message: &str,
        traceback: Option<&str>,
        source_id: Option<i64>,
    ) -> Self {
        Entry {
            at,
            level,
            component: prefix(component, 64),
            logger: prefix(logger, 128),
            message: clip(&redact(message), MESSAGE_LIMIT),
            traceback: traceback.filter(|t| !t.is_empty()).map(|t| clip(&redact(t), TRACEBACK_LIMIT)),
            source_id,
            consumer: None,
        }
    }

    fn key(&self) -> EntryKey {
        (self.component.clone(), self.logger.clone(), self.level, normal(&self.message))
    }
}

/// Write entries, folding one seen again within a minute into its first row,
/// found in this batch or in the table.
pub async fn write_collapsed(db: &mut PgConnection, entries: Vec<Entry>) -> sqlx::Result<()> {
    Collapser::new(true).write(db, entries).await
}

/// Folds an identical entry seen again within a minute into its first row.
/// With `from_db`, the earlier row is looked up in the table (for a short-lived
/// collapser, as in a request); otherwise it remembers the rows it wrote.
#[derive(Default)]
pub struct Collapser {
    recent: HashMap<EntryKey, (i64, DateTime<Utc>)>,
    from_db: bool,
}

impl Collapser {
    pub fn new(from_db: bool) -> Self {
        Collapser { recent: HashMap::new(), from_db }
    }

    async fn find(&self, db: &mut PgConnection, entry: &Entry, key: &EntryKey) -> sqlx::Result<Option<(i64, DateTime<Utc>)>> {
        if let Some(known) = self.recent.get(key) {
            return Ok(Some(*known));
        }
        if !self.from_db {
            return Ok(None);
        }
        let cutoff = entry.at - Duration::seconds(COLLAPSE_SECONDS);
        let rows: Vec<(i64, DateTime<Utc>, String)> = sqlx::query_as(
            "SELECT id, last_at, message FROM log_entry \
             WHERE component = $1 AND logger = $2 AND level = $3 AND last_at >= $4 \
             ORDER BY id DESC LIMIT 50",
        )
        .bind(&entry.component)
        .bind(&entry.logger)
        .bind(entry.level)
        .bind(cutoff)
        .fetch_all(&mut *db)
        .await?;
        Ok(rows.into_iter().find(|(_, _, m)| normal(m) == key.3).map(|(id, at, _)| (id, at)))
    }

    pub async fn write(&mut self, db: &mut PgConnection, entries: Vec<Entry>) -> sqlx::Result<()> {
        for entry in entries {
            let key = entry.key();
            if let Some((id, last)) = self.find(db, &entry, &key).await?
                && (entry.at - last).num_microseconds().is_some_and(|d| d.abs() <= COLLAPSE_SECONDS * 1_000_000)
            {
                let updated = sqlx::query(
                    "UPDATE log_entry SET repeat_count = repeat_count + 1, last_at = greatest(last_at, $2) WHERE id = $1",
                )
                .bind(id)
                .bind(entry.at)
                .execute(&mut *db)
                .await?
                .rows_affected();
                if updated > 0 {
                    self.recent.insert(key, (id, entry.at.max(last)));
                    continue;
                }
            }
            let id: i64 = sqlx::query_scalar(
                "INSERT INTO log_entry (at, last_at, level, component, source_id, consumer, logger, message, traceback) \
                 VALUES ($1, $1, $2, $3, $4, $5, $6, $7, $8) RETURNING id",
            )
            .bind(entry.at)
            .bind(entry.level)
            .bind(&entry.component)
            .bind(entry.source_id)
            .bind(&entry.consumer)
            .bind(&entry.logger)
            .bind(&entry.message)
            .bind(&entry.traceback)
            .fetch_one(&mut *db)
            .await?;
            self.recent.insert(key, (id, entry.at));
        }
        if self.recent.len() > 500
            && let Some(newest) = self.recent.values().map(|(_, at)| *at).max()
        {
            self.recent.retain(|_, (_, at)| (newest - *at).num_seconds() <= COLLAPSE_SECONDS);
        }
        Ok(())
    }
}

/// Delete entries past the retention days, then the oldest beyond the row limit.
pub async fn prune(db: &mut PgConnection, now: DateTime<Utc>) -> sqlx::Result<u64> {
    let days = settings::get(&mut *db, "logs.retention_days").await?.as_i64().unwrap_or(30);
    let limit = settings::get(&mut *db, "logs.max_rows").await?.as_i64().unwrap_or(100_000);
    let mut removed = sqlx::query("DELETE FROM log_entry WHERE last_at < $1")
        .bind(now - Duration::days(days))
        .execute(&mut *db)
        .await?
        .rows_affected();
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM log_entry").fetch_one(&mut *db).await?;
    if total > limit {
        let cutoff: Option<i64> = sqlx::query_scalar("SELECT id FROM log_entry ORDER BY id DESC OFFSET $1 LIMIT 1")
            .bind(limit)
            .fetch_optional(&mut *db)
            .await?;
        if let Some(cutoff) = cutoff {
            removed += sqlx::query("DELETE FROM log_entry WHERE id <= $1").bind(cutoff).execute(&mut *db).await?.rows_affected();
        }
    }
    Ok(removed)
}

// ---------------------------------------------------------------- reported by extensions

pub const MAX_INGEST_ENTRIES: usize = 100;
pub const MAX_INGEST_BYTES: usize = 256 * 1024;
pub const INGEST_PER_HOUR: i64 = 600;
pub const INGEST_LEVELS: [(&str, i16); 3] = [("warning", WARNING), ("error", ERROR), ("critical", CRITICAL)];
pub const DROP_LOGGER: &str = "enc0re.ingest";

static RFC3339: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|([+-])(\d{2}):(\d{2}))$").expect("rfc3339")
});

pub enum LogsError {
    Invalid(String),
    Db(sqlx::Error),
}

impl From<sqlx::Error> for LogsError {
    fn from(e: sqlx::Error) -> Self {
        LogsError::Db(e)
    }
}

fn invalid<T>(message: String) -> Result<T, LogsError> {
    Err(LogsError::Invalid(message))
}

/// `at` as Python's `fromisoformat` reads a time the pattern allows: extra
/// fraction digits are dropped. A time it can't build (Feb 30, hour 25) is
/// refused like one that doesn't match.
fn parse_at(at: &str) -> Option<DateTime<Utc>> {
    let c = RFC3339.captures(at)?;
    let n = |i: usize| c.get(i).map_or(0, |m| m.as_str().parse::<u32>().unwrap_or(u32::MAX));
    let date = NaiveDate::from_ymd_opt(n(1) as i32, n(2), n(3))?;
    let micros = c.get(7).map_or(0, |m| {
        let digits: String = m.as_str().chars().chain(std::iter::repeat('0')).take(6).collect();
        digits.parse::<u32>().unwrap_or(0)
    });
    let time = NaiveTime::from_hms_micro_opt(n(4), n(5), n(6), micros)?;
    let offset = match c.get(9) {
        None => 0,
        Some(sign) => {
            let seconds = (n(10) * 3600 + n(11) * 60) as i32;
            if sign.as_str() == "-" { -seconds } else { seconds }
        }
    };
    let tz = FixedOffset::east_opt(offset)?;
    tz.from_local_datetime(&date.and_time(time)).single().map(|dt| dt.with_timezone(&Utc))
}

type Parsed = (DateTime<Utc>, i16, String, String, Option<String>);

fn parse(body: &Value) -> Result<Vec<Parsed>, LogsError> {
    let Some(raw) = body.as_object().and_then(|b| b.get("entries")).and_then(Value::as_array) else {
        return invalid("The body must be a JSON object with an 'entries' list.".into());
    };
    if !(1..=MAX_INGEST_ENTRIES).contains(&raw.len()) {
        return invalid(format!("'entries' must hold 1 to {MAX_INGEST_ENTRIES} entries."));
    }
    let mut out = Vec::new();
    for (index, item) in raw.iter().enumerate() {
        let place = format!("entries[{index}]");
        let Some(item) = item.as_object() else { return invalid(format!("{place} must be an object.")) };
        let level = item.get("level").and_then(Value::as_str).map(str::to_lowercase);
        let Some(level) = level.and_then(|l| INGEST_LEVELS.iter().find(|(name, _)| *name == l).map(|(_, n)| *n)) else {
            return invalid(format!("{place}.level must be one of warning, error, critical."));
        };
        let Some(when) = item.get("at").and_then(Value::as_str).and_then(parse_at) else {
            return invalid(format!("{place}.at must be an RFC 3339 time with an offset."));
        };
        let logger = match item.get("logger") {
            Some(Value::String(s)) if (1..=128).contains(&s.chars().count()) => s.clone(),
            _ => return invalid(format!("{place}.logger must be a string of 1 to 128 characters.")),
        };
        let message = match item.get("message") {
            Some(Value::String(s)) if !s.is_empty() => s.clone(),
            _ => return invalid(format!("{place}.message must be a non-empty string.")),
        };
        let trace = match item.get("traceback") {
            None | Some(Value::Null) => None,
            Some(Value::String(s)) => Some(s.clone()),
            Some(_) => return invalid(format!("{place}.traceback must be a string.")),
        };
        out.push((when, level, logger, message, trace));
    }
    Ok(out)
}

/// Store an extension's entries; returns (stored, dropped by the hourly
/// limit). The caller holds the source's write lock, so the count is not racy.
/// Log entries a release source or a completion consumer sent, under its
/// name as the component; at most `INGEST_PER_HOUR` an hour for each.
pub async fn record_ingested(
    db: &mut PgConnection,
    reporter: Reporter<'_>,
    name: &str,
    body: &Value,
) -> Result<(usize, usize), LogsError> {
    let parsed = parse(body)?;
    let now = Utc::now();
    let (source_id, consumer) = match reporter {
        Reporter::Source(id) => (Some(id), None),
        Reporter::Consumer(c) => (None, Some(c.to_owned())),
    };
    let used: i64 = sqlx::query_scalar(
        "SELECT coalesce(sum(repeat_count), 0)::bigint FROM log_entry \
         WHERE (source_id = $1 OR consumer = $2) AND last_at >= $3 AND logger <> $4",
    )
    .bind(source_id)
    .bind(&consumer)
    .bind(now - Duration::hours(1))
    .bind(DROP_LOGGER)
    .fetch_one(&mut *db)
    .await?;
    let owned = |mut entry: Entry| {
        entry.consumer = consumer.clone();
        entry
    };
    let room = (INGEST_PER_HOUR - used).max(0) as usize;
    let kept = parsed.len().min(room);
    let dropped = parsed.len() - kept;
    let mut entries: Vec<Entry> = parsed
        .into_iter()
        .take(kept)
        // A source's clock is not trusted: nothing from the future.
        .map(|(when, level, logger, message, trace)| {
            owned(Entry::new(when.min(now), level, name, &logger, &message, trace.as_deref(), source_id))
        })
        .collect();
    if dropped > 0 {
        entries.push(owned(Entry::new(
            now,
            WARNING,
            name,
            DROP_LOGGER,
            &format!("{dropped} log entries dropped: more than {INGEST_PER_HOUR} per hour"),
            None,
            source_id,
        )));
    }
    write_collapsed(db, entries).await?;
    Ok((kept, dropped))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redacts_like_python() {
        let cases = [
            ("token cs_abcdefghijklmnopqrstu here", "token cs_[redacted] here"),
            ("Authorization: Bearer abc\nnext", "Authorization: [redacted]\nnext"),
            ("sent bearer abcdefgh123", "sent Bearer [redacted]"),
            ("https://user:pw@example.com/x", "https://[redacted]@example.com/x"),
            ("https://hooks.slack.com/services/T0/B0/xyz ok", "https://hooks.slack.com/services/[redacted] ok"),
            ("GET /a?b=1&token=abc&c=2", "GET /a?b=1&token=[redacted]&c=2"),
            ("password=hunter2, next", "password=[redacted], next"),
            (r#"{"api_key": "abc123"}"#, r#"{"api_key": "[redacted]"}"#),
            ("/reset/abcdefghijklmnop1234", "/reset/[redacted]"),
        ];
        for (text, want) in cases {
            assert_eq!(redact(text), want, "{text}");
        }
    }

    #[test]
    fn reads_times_like_fromisoformat() {
        let iso = |s: &str| parse_at(s).map(|t| t.to_rfc3339());
        assert_eq!(iso("2026-01-01 10:00:00.1234567891+02:00").unwrap(), "2026-01-01T08:00:00.123456+00:00");
        assert_eq!(iso("2026-01-01T00:00:00+23:59").unwrap(), "2025-12-31T00:01:00+00:00");
        for bad in ["2026-02-30T00:00:00Z", "2026-01-01T25:00:00Z", "2026-01-01T00:00:00+24:00", "2026-01-01T00:00:00"] {
            assert!(parse_at(bad).is_none(), "{bad}");
        }
    }
}
