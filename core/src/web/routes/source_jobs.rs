//! Source-scoped job telemetry and manager controls (the Python core's
//! `enc0re.web.routes.source_jobs`).
//!
//! An adapter reports its scheduled jobs with `PUT /api/ingest/v1/jobs` (a
//! heartbeat); managers see them and queue a run, which the next heartbeat
//! answers with. The state lives in `release_source.job_state`.

use axum::body::Bytes;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use chrono::{DateTime, FixedOffset, Utc};
use serde_json::{Map, Value, json};

use super::ingest::AuthedSource;
use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::store;
use crate::ingest::timestamp;
use crate::time::isoformat;
use crate::web::AppState;
use crate::web::extract::PathParams;
use crate::web::session::{Admin, Manager};

/// Manager routes (cookie API).
pub fn router() -> Router<AppState> {
    Router::new()
        .route("/source-jobs", get(list_jobs))
        .route("/source-jobs/{source_id}/{job_key}", post(queue_job))
}

/// The adapter's heartbeat (token API).
pub fn adapter_router() -> Router<AppState> {
    Router::new().route("/api/ingest/v1/jobs", put(report_jobs))
}

const JOB_KEY_PATTERN: &str = "^[a-z][a-z0-9-]{0,31}$";
const MAX_JOBS: usize = 32;
const RETIRED_KEPT: usize = 32;

fn valid_job_key(key: &str) -> bool {
    let mut chars = key.chars();
    chars.next().is_some_and(|c| c.is_ascii_lowercase())
        && key.len() <= 32
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// Seen within the last minute.
fn online(state: &Value, now: DateTime<Utc>) -> bool {
    state
        .get("heartbeat")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .and_then(|s| DateTime::parse_from_rfc3339(s).ok())
        .is_some_and(|beat| now.signed_duration_since(beat) < chrono::Duration::seconds(60))
}

// ---------------------------------------------------------------- validation

/// The heartbeat as pydantic validates `Heartbeat` and dumps `JobReport` in
/// JSON mode: every field present, UUIDs hyphenated lowercase, times as
/// pydantic writes them.
struct Heartbeat {
    instance: String,
    jobs: Vec<(String, Map<String, Value>)>,
}

/// Pydantic's JSON form of an aware time: `Z` for UTC, else the offset.
fn pydantic_time(dt: &DateTime<FixedOffset>) -> String {
    let iso = timestamp::isoformat(dt);
    match iso.strip_suffix("+00:00") {
        Some(base) => format!("{base}Z"),
        None => iso,
    }
}

fn uuid_field(errors: &mut ValidationErrors, loc: &[&str], value: &Value) -> Option<String> {
    match value {
        Value::String(s) => match uuid::Uuid::parse_str(s) {
            Ok(u) => Some(u.hyphenated().to_string()),
            Err(e) => {
                errors.push(loc, "uuid_parsing", format!("Input should be a valid UUID, {e}"));
                None
            }
        },
        _ => {
            errors.push(loc, "uuid_type", "UUID input should be a string, bytes or UUID object");
            None
        }
    }
}

fn time_field(errors: &mut ValidationErrors, loc: &[&str], value: &Value) -> Option<DateTime<FixedOffset>> {
    let text = match value {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => {
            errors.push(loc, "datetime_type", "Input should be a valid datetime");
            return None;
        }
    };
    match timestamp::parse_aware(&text) {
        Ok(dt) => Some(dt),
        Err(message) => {
            let kind = if message == "Input should have timezone info" {
                "timezone_aware"
            } else {
                "datetime_from_date_parsing"
            };
            errors.push(loc, kind, message);
            None
        }
    }
}

fn string_field(errors: &mut ValidationErrors, loc: &[&str], value: &Value, min: usize, max: usize) -> Option<String> {
    let Value::String(s) = value else {
        errors.push(loc, "string_type", "Input should be a valid string");
        return None;
    };
    let n = s.chars().count();
    if n < min {
        errors.push(loc, "string_too_short", format!("String should have at least {min} character{}", if min == 1 { "" } else { "s" }));
        None
    } else if n > max {
        errors.push(loc, "string_too_long", format!("String should have at most {max} characters"));
        None
    } else {
        Some(s.clone())
    }
}

fn float_field(errors: &mut ValidationErrors, loc: &[&str], value: &Value) -> Option<f64> {
    let v = match value {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => match s.trim().parse::<f64>() {
            Ok(v) => Some(v),
            Err(_) => {
                errors.push(loc, "float_parsing", "Input should be a valid number, unable to parse string as a number");
                return None;
            }
        },
        _ => {
            errors.push(loc, "float_type", "Input should be a valid number");
            return None;
        }
    }?;
    if !v.is_finite() {
        errors.push(loc, "finite_number", "Input should be a finite number");
        None
    } else if v < 0.0 {
        errors.push(loc, "greater_than_equal", "Input should be greater than or equal to 0");
        None
    } else {
        Some(v)
    }
}

/// One `JobReport`, dumped (the caller drops it when `errors` isn't empty) as pydantic's `model_dump(mode="json")`.
fn job_report(errors: &mut ValidationErrors, key: &str, raw: &Value) -> Option<Map<String, Value>> {
    let Value::Object(obj) = raw else {
        errors.push(
            &["body", "jobs", key],
            "model_attributes_type",
            "Input should be a valid dictionary or object to extract fields from",
        );
        return None;
    };
    let field = |name: &str| obj.get(name).filter(|v| !v.is_null());
    let loc = |name: &'static str| -> [&str; 4] { ["body", "jobs", key, name] };
    let mut out = Map::new();
    let label = match obj.get("label") {
        None => {
            errors.push(&loc("label"), "missing", "Field required");
            None
        }
        Some(v) => string_field(errors, &loc("label"), v, 1, 80),
    };
    out.insert("label".into(), json!(label));
    for name in ["next_at"] {
        let v = field(name).and_then(|v| time_field(errors, &loc("next_at"), v));
        out.insert(name.into(), json!(v.as_ref().map(pydantic_time)));
    }
    for name in ["run_id", "request_id"] {
        let l = if name == "run_id" { loc("run_id") } else { loc("request_id") };
        let v = field(name).and_then(|v| uuid_field(errors, &l, v));
        out.insert(name.into(), json!(v));
    }
    for name in ["started_at", "finished_at"] {
        let l = if name == "started_at" { loc("started_at") } else { loc("finished_at") };
        let v = field(name).and_then(|v| time_field(errors, &l, v));
        out.insert(name.into(), json!(v.as_ref().map(pydantic_time)));
    }
    let result = field("result").and_then(|v| match v.as_str() {
        Some(s @ ("running" | "succeeded" | "failed")) => Some(s.to_owned()),
        _ => {
            errors.push(&loc("result"), "literal_error", "Input should be 'running', 'succeeded' or 'failed'");
            None
        }
    });
    out.insert("result".into(), json!(result));
    let duration = field("duration").and_then(|v| float_field(errors, &loc("duration"), v));
    out.insert("duration".into(), json!(duration));
    let error = field("error").and_then(|v| string_field(errors, &loc("error"), v, 0, 160));
    out.insert("error".into(), json!(error));
    Some(out)
}

fn parse_heartbeat(body: &Bytes) -> ApiResult<Heartbeat> {
    let mut errors = ValidationErrors::default();
    let value: Value = match serde_json::from_slice(body) {
        Ok(v) => v,
        Err(_) => {
            return Err(errors.field(&["body"], "json_invalid", "JSON decode error").into_error());
        }
    };
    let Value::Object(obj) = value else {
        return Err(errors
            .field(&["body"], "model_attributes_type", "Input should be a valid dictionary or object to extract fields from")
            .into_error());
    };
    let instance = match obj.get("instance") {
        None => {
            errors.push(&["body", "instance"], "missing", "Field required");
            None
        }
        Some(v) => uuid_field(&mut errors, &["body", "instance"], v),
    };
    let mut jobs = Vec::new();
    match obj.get("jobs") {
        None => errors.push(&["body", "jobs"], "missing", "Field required"),
        // Pydantic stops at the 33rd item, so the count isn't known.
        Some(Value::Object(map)) if map.len() > MAX_JOBS => errors.push(
            &["body", "jobs"],
            "too_long",
            format!("Dictionary should have at most {MAX_JOBS} items after validation, not more"),
        ),
        Some(Value::Object(map)) => {
            for (key, raw) in map {
                let mut item = ValidationErrors::default();
                if !valid_job_key(key) {
                    item.push(
                        &["body", "jobs", key, "[key]"],
                        "string_pattern_mismatch",
                        format!("String should match pattern '{JOB_KEY_PATTERN}'"),
                    );
                }
                let report = job_report(&mut item, key, raw);
                if item.is_empty() {
                    jobs.push((key.clone(), report.unwrap_or_default()));
                } else {
                    errors.extend(item);
                }
            }
        }
        Some(_) => {
            errors.push(&["body", "jobs"], "dict_type", "Input should be a valid dictionary");
        }
    }
    errors.finish()?;
    Ok(Heartbeat { instance: instance.unwrap_or_default(), jobs })
}

// ---------------------------------------------------------------- handlers

async fn report_jobs(
    State(state): State<AppState>,
    AuthedSource(source): AuthedSource,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let beat = parse_heartbeat(&body)?;
    let mut tx = state.pool.begin().await?;
    let source = store::lock_for_write(&mut tx, &source).await?;
    if !source.enabled {
        return Err(ApiError::forbidden("Source disabled."));
    }
    let previous: Value = sqlx::query_scalar("SELECT job_state FROM release_source WHERE id = $1")
        .bind(source.id)
        .fetch_one(&mut *tx)
        .await?;
    let now = Utc::now();
    let instance = beat.instance;
    let retired_before: Vec<Value> = previous.get("retired").and_then(Value::as_array).cloned().unwrap_or_default();
    if retired_before.iter().any(|r| r.as_str() == Some(&instance)) {
        return Err(ApiError::conflict("Runner has been replaced."));
    }
    let previous_instance = previous.get("instance").filter(|v| !v.is_null());
    let replaced = previous_instance.is_some_and(|p| p.as_str() != Some(&instance));
    let mut retired = retired_before;
    if replaced {
        let keep = retired.len().saturating_sub(RETIRED_KEPT - 1);
        retired = retired.split_off(keep);
        retired.push(previous_instance.cloned().unwrap_or(Value::Null));
    }
    let empty = Map::new();
    let previous_jobs = previous.get("jobs").and_then(Value::as_object).unwrap_or(&empty);
    let mut jobs = Map::new();
    for (key, data) in beat.jobs {
        let mut job = previous_jobs.get(&key).and_then(Value::as_object).cloned().unwrap_or_default();
        if replaced && job.get("result").and_then(Value::as_str) == Some("running") {
            job.insert("result".into(), json!("interrupted"));
            job.insert("finished_at".into(), json!(isoformat(&now)));
        }
        let mut queued = job.get("queued").cloned().filter(crate::settings::truthy);
        if !data["run_id"].is_null() {
            if let Some(q) = &queued {
                let same_request = data["request_id"] == q["id"];
                let started_after = data["started_at"]
                    .as_str()
                    .zip(q["at"].as_str())
                    .and_then(|(s, at)| Some((DateTime::parse_from_rfc3339(s).ok()?, DateTime::parse_from_rfc3339(at).ok()?)))
                    .is_some_and(|(s, at)| s >= at);
                if same_request || started_after {
                    queued = None;
                }
            }
            for (k, v) in data {
                job.insert(k, v);
            }
        } else {
            job.insert("label".into(), data["label"].clone());
            job.insert("next_at".into(), data["next_at"].clone());
        }
        job.insert("queued".into(), queued.unwrap_or(Value::Null));
        jobs.insert(key, Value::Object(job));
    }
    let new_state = json!({
        "instance": instance,
        "heartbeat": isoformat(&now),
        "retired": retired,
        "jobs": jobs,
    });
    sqlx::query("UPDATE release_source SET job_state = $2 WHERE id = $1")
        .bind(source.id)
        .bind(&new_state)
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    let mut pending: Vec<Value> = jobs
        .iter()
        .filter_map(|(key, job)| {
            let queued = job.get("queued").and_then(Value::as_object)?;
            let mut item = Map::from_iter([("job".to_owned(), json!(key))]);
            item.extend(queued.clone());
            Some(Value::Object(item))
        })
        .collect();
    pending.sort_by(|a, b| a["at"].as_str().cmp(&b["at"].as_str()));
    Ok(Json(json!({ "pending": pending })))
}

#[derive(sqlx::FromRow)]
struct SourceJobs {
    id: i64,
    name: String,
    label: String,
    enabled: bool,
    job_state: Value,
}

async fn list_jobs(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<Value>>> {
    let sources: Vec<SourceJobs> =
        sqlx::query_as("SELECT id, name, label, enabled, job_state FROM release_source ORDER BY name")
            .fetch_all(&state.pool)
            .await?;
    let now = Utc::now();
    let mut out = Vec::new();
    for source in sources {
        let is_online = online(&source.job_state, now);
        let Some(jobs) = source.job_state.get("jobs").and_then(Value::as_object) else { continue };
        let mut keys: Vec<&String> = jobs.keys().collect();
        keys.sort();
        for key in keys {
            let mut item = Map::new();
            item.insert("source_id".into(), json!(source.id));
            item.insert("source".into(), json!(source.label));
            item.insert("job".into(), json!(key));
            item.insert("enabled".into(), json!(source.enabled));
            item.insert("online".into(), json!(is_online));
            if let Some(job) = jobs[key].as_object() {
                for (k, v) in job {
                    item.insert(k.clone(), v.clone());
                }
            }
            out.push(Value::Object(item));
        }
    }
    Ok(Json(out))
}

async fn queue_job(
    State(state): State<AppState>,
    Admin(authed): Admin,
    PathParams((source_id, job_key)): PathParams<(i64, String)>,
) -> ApiResult<Response> {
    if !valid_job_key(&job_key) {
        return Err(ValidationErrors::default()
            .field(&["path", "job_key"], "string_pattern_mismatch", format!("String should match pattern '{JOB_KEY_PATTERN}'"))
            .into_error());
    }
    let mut tx = state.pool.begin().await?;
    let source: Option<SourceJobs> =
        sqlx::query_as("SELECT id, name, label, enabled, job_state FROM release_source WHERE id = $1 FOR UPDATE")
            .bind(source_id)
            .fetch_optional(&mut *tx)
            .await?;
    let Some(source) = source else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such source."));
    };
    let Some(job) = source.job_state.get("jobs").and_then(|j| j.get(&job_key)).cloned() else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such job."));
    };
    let now = Utc::now();
    if !source.enabled || !online(&source.job_state, now) {
        return Err(ApiError::conflict("Source is disabled or offline."));
    }
    let queued = job.get("queued").cloned().unwrap_or(Value::Null);
    let running = job.get("result").and_then(Value::as_str) == Some("running");
    if crate::settings::truthy(&queued) || running {
        return Ok((StatusCode::ACCEPTED, Json(json!({"queued": queued, "running": running}))).into_response());
    }
    let request = json!({"id": uuid::Uuid::new_v4().hyphenated().to_string(), "at": isoformat(&now)});
    let mut new_state = source.job_state.clone();
    let mut job = job;
    job["queued"] = request.clone();
    new_state["jobs"][&job_key] = job;
    sqlx::query("UPDATE release_source SET job_state = $2 WHERE id = $1")
        .bind(source.id)
        .bind(&new_state)
        .execute(&mut *tx)
        .await?;
    let details = Map::from_iter([("job".to_owned(), json!(job_key))]);
    activity::record(&mut tx, Some(&authed.user), "source.job_requested", Target::new("source", Some(source.id), &source.name), details)
        .await?;
    tx.commit().await?;
    Ok((StatusCode::ACCEPTED, Json(json!({"queued": request, "running": false}))).into_response())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn job_keys() {
        assert!(valid_job_key("sync"));
        assert!(valid_job_key("a-1"));
        assert!(!valid_job_key("1a"));
        assert!(!valid_job_key("Sync"));
        assert!(!valid_job_key(&"a".repeat(33)));
    }
}
