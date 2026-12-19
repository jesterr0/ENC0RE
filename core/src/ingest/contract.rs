//! The release-source contract's payloads, validated as the Python core's
//! pydantic models validate them (`enc0re.ingest`): the same checks in the same
//! order, the same messages, and the same error locations after its filtering
//! (union branch tags dropped, one message per field and item).
//!
//! `core/tests/fixtures/ingest_golden.json` holds the Python core's answers to
//! valid and invalid payloads; the unit test below checks each one.

use std::str::FromStr;
use std::sync::LazyLock;

use regex::Regex;
use rust_decimal::{Decimal, RoundingStrategy};
use serde_json::{Map, Value, json};

use super::timestamp;
use crate::variants::py_repr;

pub const SUPPORTED_CONTRACTS: [&str; 1] = ["1.0"];
pub const MAX_BATCH: usize = 500;

static SLUG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[a-z0-9][a-z0-9-]*$").unwrap());
static IMDB: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^tt\d{1,10}$").unwrap());
static URL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^https?://\S+$").unwrap());

/// A refused payload: `{"detail": {"code", "message", ...extra}}` with a status.
#[derive(Debug, Clone, PartialEq)]
pub struct IngestError {
    pub status: u16,
    pub detail: Value,
}

impl IngestError {
    pub fn new(status: u16, code: &str, message: impl Into<String>) -> Self {
        Self { status, detail: json!({"code": code, "message": message.into()}) }
    }

    pub fn with(mut self, key: &str, value: impl Into<Value>) -> Self {
        self.detail[key] = value.into();
        self
    }

    fn invalid(message: &str, errors: Vec<Value>) -> Self {
        Self::new(422, "invalid_batch", message).with("errors", errors)
    }
}

/// Python's `repr()` of a JSON value, for "Contract '2.0' is not supported."
pub fn py_value_repr(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".into(),
        Some(Value::String(s)) => py_repr(s),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Array(items)) => {
            format!("[{}]", items.iter().map(|v| py_value_repr(Some(v))).collect::<Vec<_>>().join(", "))
        }
        Some(Value::Object(map)) => format!(
            "{{{}}}",
            map.iter().map(|(k, v)| format!("{}: {}", py_repr(k), py_value_repr(Some(v)))).collect::<Vec<_>>().join(", ")
        ),
    }
}

// ---------------------------------------------------------------- errors

/// Errors collected for one model, with their location below it.
#[derive(Default)]
struct Errors(Vec<(Vec<String>, String)>);

impl Errors {
    fn push(&mut self, loc: &[&str], message: impl Into<String>) {
        self.0.push((loc.iter().map(|s| (*s).to_owned()).collect(), message.into()));
    }

    fn push_owned(&mut self, loc: Vec<String>, message: impl Into<String>) {
        self.0.push((loc, message.into()));
    }

    fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// `_errors()`: `{"index", "field", "message"}`, one per (index, field).
    fn report(self, index: Option<usize>, out: &mut Vec<Value>, seen: &mut Vec<(Option<usize>, String)>) {
        for (loc, message) in self.0 {
            let field = loc.join(".");
            let key = (index, field.clone());
            if !seen.contains(&key) {
                seen.push(key);
                out.push(json!({"index": index, "field": field, "message": message}));
            }
        }
    }
}

fn chars(s: &str) -> usize {
    s.chars().count()
}

fn s_char(n: usize) -> &'static str {
    if n == 1 { "character" } else { "characters" }
}

fn s_item(n: usize) -> &'static str {
    if n == 1 { "item" } else { "items" }
}

/// A string field. `Ok(None)`: absent or null where that is allowed.
fn string(
    errors: &mut Errors,
    obj: &Map<String, Value>,
    name: &str,
    required: bool,
    min: usize,
    max: usize,
) -> Option<String> {
    match obj.get(name) {
        None if required => {
            errors.push(&[name], "Field required");
            None
        }
        None => None,
        Some(Value::Null) if !required => None,
        Some(Value::String(s)) => {
            let n = chars(s);
            if n < min {
                errors.push(&[name], format!("String should have at least {min} {}", s_char(min)));
                None
            } else if n > max {
                errors.push(&[name], format!("String should have at most {max} {}", s_char(max)));
                None
            } else {
                Some(s.clone())
            }
        }
        Some(_) => {
            errors.push(&[name], "Input should be a valid string");
            None
        }
    }
}

/// A strict integer field (JSON integers only), optional.
fn strict_int(errors: &mut Errors, obj: &Map<String, Value>, name: &str, rule: IntRule) -> Option<i64> {
    match obj.get(name) {
        None | Some(Value::Null) => None,
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => {
            let v = n.as_i64().unwrap_or(i64::MAX);
            let refusal = match rule {
                IntRule::Positive if v <= 0 => Some("Input should be greater than 0".to_owned()),
                IntRule::Range(min, _) if v < min => Some(format!("Input should be greater than or equal to {min}")),
                IntRule::Range(_, max) if v > max => Some(format!("Input should be less than or equal to {max}")),
                _ => None,
            };
            match refusal {
                Some(message) => {
                    errors.push(&[name], message);
                    None
                }
                None => Some(v),
            }
        }
        Some(_) => {
            errors.push(&[name], "Input should be a valid integer");
            None
        }
    }
}

#[derive(Clone, Copy)]
enum IntRule {
    Positive,
    Range(i64, i64),
}

fn literal_message(allowed: &[&str]) -> String {
    let quoted: Vec<String> = allowed.iter().map(|a| format!("'{a}'")).collect();
    match quoted.as_slice() {
        [one] => format!("Input should be {one}"),
        [rest @ .., last] => format!("Input should be {} or {last}", rest.join(", ")),
        [] => String::new(),
    }
}

fn literal(errors: &mut Errors, value: &Value, loc: &[&str], allowed: &[&str]) -> Option<String> {
    match value.as_str().filter(|s| allowed.contains(s)) {
        Some(s) => Some(s.to_owned()),
        None => {
            errors.push(loc, literal_message(allowed));
            None
        }
    }
}

const SLUG_ERROR: &str = "Value error, must be a lowercase slug like '2160p' or 'hdr10plus'";

fn slug(value: &str) -> Option<String> {
    let v = value.trim().to_lowercase();
    (SLUG.is_match(&v) && chars(&v) <= 32).then_some(v)
}

/// `Slug | list[Slug]` (1 to 8). Union errors keep the first branch's message
/// per location, as the Python core's filtering does.
fn slug_or_list(errors: &mut Errors, loc: Vec<String>, value: &Value) -> Option<Value> {
    match value {
        Value::String(s) => match slug(s) {
            Some(v) => Some(Value::String(v)),
            None => {
                errors.push_owned(loc, SLUG_ERROR);
                None
            }
        },
        Value::Array(items) => {
            let mut clean = Vec::new();
            let mut item_errors = Vec::new();
            for (i, item) in items.iter().enumerate() {
                let mut at = loc.clone();
                at.push(i.to_string());
                match item.as_str() {
                    Some(s) => match slug(s) {
                        Some(v) => clean.push(Value::String(v)),
                        None => item_errors.push((at, SLUG_ERROR)),
                    },
                    None => item_errors.push((at, "Input should be a valid string")),
                }
            }
            // The list branch's length error is filtered out as a duplicate of
            // the string branch's location.
            if item_errors.is_empty() && (1..=8).contains(&items.len()) {
                return Some(Value::Array(clean));
            }
            errors.push_owned(loc, "Input should be a valid string");
            for (at, message) in item_errors {
                errors.push_owned(at, message);
            }
            None
        }
        _ => {
            errors.push_owned(loc, "Input should be a valid string");
            None
        }
    }
}

// ---------------------------------------------------------------- models

fn model_error(name: &str) -> String {
    format!("Input should be a valid dictionary or instance of {name}")
}

/// `ExternalIds`, dumped without nulls; `None` when invalid.
fn external_ids(errors: &mut Errors, value: Option<&Value>) -> Option<Value> {
    let Some(value) = value else { return Some(json!({})) };
    let Value::Object(obj) = value else {
        errors.push(&["external_ids"], model_error("ExternalIds"));
        return None;
    };
    let mut inner = Errors::default();
    let mut out = Map::new();
    match obj.get("tmdb") {
        None | Some(Value::Null) => {}
        Some(Value::Object(tmdb)) => {
            let mut t = Errors::default();
            let media_type = match tmdb.get("media_type") {
                None => {
                    t.push(&["media_type"], "Field required");
                    None
                }
                Some(v) => literal(&mut t, v, &["media_type"], &["movie", "tv"]),
            };
            let id = match tmdb.get("id") {
                None => {
                    t.push(&["id"], "Field required");
                    None
                }
                Some(Value::Null) => {
                    t.push(&["id"], "Input should be a valid integer");
                    None
                }
                Some(_) => strict_int(&mut t, tmdb, "id", IntRule::Positive),
            };
            if t.is_empty() {
                out.insert("tmdb".into(), json!({"media_type": media_type, "id": id}));
            }
            for (loc, message) in t.0 {
                let mut at = vec!["tmdb".to_owned()];
                at.extend(loc);
                inner.push_owned(at, message);
            }
        }
        Some(_) => inner.push(&["tmdb"], model_error("TmdbId")),
    }
    match obj.get("imdb") {
        None | Some(Value::Null) => {}
        Some(Value::String(s)) if IMDB.is_match(s) => {
            out.insert("imdb".into(), s.clone().into());
        }
        Some(Value::String(_)) => inner.push(&["imdb"], r"String should match pattern '^tt\d{1,10}$'"),
        Some(_) => inner.push(&["imdb"], "Input should be a valid string"),
    }
    if let Some(tvdb) = strict_int(&mut inner, obj, "tvdb", IntRule::Positive) {
        out.insert("tvdb".into(), tvdb.into());
    }
    prefix(errors, "external_ids", inner).then_some(Value::Object(out))
}

/// Move `inner`'s errors under `name`; true when there were none.
fn prefix(errors: &mut Errors, name: &str, inner: Errors) -> bool {
    let ok = inner.is_empty();
    for (loc, message) in inner.0 {
        let mut at = vec![name.to_owned()];
        at.extend(loc);
        errors.push_owned(at, message);
    }
    ok
}

/// The contract's `Evidence`, dumped without nulls; `None` when invalid.
fn evidence(errors: &mut Errors, value: Option<&Value>) -> Option<Value> {
    let Some(value) = value else { return Some(json!({})) };
    let Value::Object(obj) = value else {
        errors.push(&["evidence"], model_error("Evidence"));
        return None;
    };
    let mut e = Errors::default();
    let mut out = Map::new();
    if let Some(group) = string(&mut e, obj, "group", false, 1, 64) {
        out.insert("group".into(), group.into());
    }
    match obj.get("scope") {
        None | Some(Value::Null) => {}
        Some(v) => {
            if let Some(scope) = literal(&mut e, v, &["scope"], &["movie", "season", "episode", "multi_season"]) {
                out.insert("scope".into(), scope.into());
            }
        }
    }
    if let Some(season) = strict_int(&mut e, obj, "season", IntRule::Range(0, 9999)) {
        out.insert("season".into(), season.into());
    }
    if let Some(episode) = strict_int(&mut e, obj, "episode", IntRule::Range(0, 99999)) {
        out.insert("episode".into(), episode.into());
    }
    for name in ["resolution", "dynamic_range", "cut", "extra"] {
        match obj.get(name) {
            None | Some(Value::Null) => {}
            Some(v) => {
                if let Some(value) = slug_or_list(&mut e, vec![name.to_owned()], v) {
                    out.insert(name.into(), value);
                }
            }
        }
    }
    match obj.get("attributes") {
        None | Some(Value::Null) => {}
        Some(Value::Object(attrs)) if attrs.len() > 16 => {
            e.push(&["attributes"], "Dictionary should have at most 16 items after validation, not more");
        }
        Some(Value::Object(attrs)) => {
            let mut clean = Map::new();
            for (key, value) in attrs {
                let loc = vec!["attributes".to_owned(), key.clone()];
                let k = slug(key);
                if k.is_none() {
                    e.push_owned(loc.clone(), SLUG_ERROR);
                }
                let v = slug_or_list(&mut e, loc, value);
                if let (Some(k), Some(v)) = (k, v) {
                    clean.insert(k, v);
                }
            }
            out.insert("attributes".into(), Value::Object(clean));
        }
        Some(_) => e.push(&["attributes"], "Input should be a valid dictionary"),
    }
    prefix(errors, "evidence", e).then_some(Value::Object(out))
}

/// A name the validator strips: blank after stripping is refused.
fn stripped_name(errors: &mut Errors, obj: &Map<String, Value>, name: &str, max: usize) -> Option<String> {
    let value = string(errors, obj, name, true, 1, max)?;
    let trimmed = value.trim();
    if trimmed.is_empty() {
        errors.push(&[name], "Value error, must not be blank");
        return None;
    }
    Some(trimmed.to_owned())
}

fn url(errors: &mut Errors, obj: &Map<String, Value>) -> Option<Option<String>> {
    let value = match obj.get("url") {
        None | Some(Value::Null) => return Some(None),
        Some(_) => string(errors, obj, "url", false, 0, 2048)?,
    };
    // Python's `$` also matches before a final newline.
    let checked = value.strip_suffix('\n').unwrap_or(&value);
    if URL.is_match(checked) {
        Some(Some(value))
    } else {
        errors.push(&["url"], "Value error, must be an http or https URL");
        None
    }
}

fn timestamp_field(errors: &mut Errors, obj: &Map<String, Value>, name: &str) -> Option<String> {
    match obj.get(name) {
        None => errors.push(&[name], "Field required"),
        Some(Value::String(s)) => match timestamp::parse_aware(s) {
            Ok(dt) => return Some(timestamp::isoformat(&dt)),
            Err(message) => errors.push(&[name], message),
        },
        Some(_) => errors.push(&[name], "Value error, must be an RFC 3339 timestamp string with an offset"),
    }
    None
}

/// One validated sighting, as the Python core's `_row()` stores it.
#[derive(Debug, Clone, PartialEq)]
pub struct SightingRow {
    pub source_item_id: String,
    pub raw_name: String,
    /// Python's `isoformat()`.
    pub published_at: String,
    pub url: Option<String>,
    pub evidence: Value,
    pub external_ids: Value,
}

fn sighting(raw: &Value, errors: &mut Errors) -> Option<SightingRow> {
    let Value::Object(obj) = raw else {
        errors.push(&[], model_error("SightingIn"));
        return None;
    };
    let source_item_id = string(errors, obj, "source_item_id", true, 1, 255);
    let raw_name = stripped_name(errors, obj, "raw_name", 512);
    let published_at = timestamp_field(errors, obj, "published_at");
    let url = url(errors, obj);
    let external_ids = external_ids(errors, obj.get("external_ids"));
    let evidence = evidence(errors, obj.get("evidence"));
    Some(SightingRow {
        source_item_id: source_item_id?,
        raw_name: raw_name?,
        published_at: published_at?,
        url: url?,
        evidence: evidence?,
        external_ids: external_ids?,
    })
}

/// One validated request, as the Python core's `_request_row()` stores it.
#[derive(Debug, Clone, PartialEq)]
pub struct RequestRow {
    pub source_item_id: String,
    pub name: String,
    pub url: Option<String>,
    pub requested_at: String,
    pub status: String,
    pub claimed_on_tracker: Option<bool>,
    /// Rounded half-even to cents, as text.
    pub reward_amount: Option<String>,
    pub reward_unit: Option<String>,
    pub evidence: Value,
    pub external_ids: Value,
}

const MAX_REWARD: i64 = 100_000_000_000_000_000;

fn reward(errors: &mut Errors, value: Option<&Value>) -> Option<Option<(String, String)>> {
    let obj = match value {
        None | Some(Value::Null) => return Some(None),
        Some(Value::Object(obj)) => obj,
        Some(_) => {
            errors.push(&["reward"], model_error("Reward"));
            return None;
        }
    };
    let mut r = Errors::default();
    let amount = match obj.get("amount") {
        None => {
            r.push(&["amount"], "Field required");
            None
        }
        Some(Value::Number(n)) => {
            let text = n.to_string();
            let parsed = if text.contains(['e', 'E']) { Decimal::from_scientific(&text) } else { Decimal::from_str(&text) };
            match parsed {
                Ok(d) if d < Decimal::ZERO => {
                    r.push(&["amount"], "Input should be greater than or equal to 0");
                    None
                }
                Ok(d) if d >= Decimal::from(MAX_REWARD) => {
                    r.push(&["amount"], "Input should be less than Decimal('1E+17')");
                    None
                }
                Ok(d) => {
                    let mut rounded = d.round_dp_with_strategy(2, RoundingStrategy::MidpointNearestEven);
                    rounded.rescale(2);
                    Some(rounded.to_string())
                }
                Err(_) => {
                    r.push(&["amount"], "Input should be less than Decimal('1E+17')");
                    None
                }
            }
        }
        Some(_) => {
            r.push(&["amount"], "Value error, must be a number");
            None
        }
    };
    let unit = stripped_name(&mut r, obj, "unit", 16);
    if !prefix(errors, "reward", r) {
        return None;
    }
    Some(Some((amount?, unit?)))
}

fn request(raw: &Value, errors: &mut Errors) -> Option<RequestRow> {
    let Value::Object(obj) = raw else {
        errors.push(&[], model_error("RequestIn"));
        return None;
    };
    let source_item_id = string(errors, obj, "source_item_id", true, 1, 255);
    let name = stripped_name(errors, obj, "name", 512);
    let requested_at = timestamp_field(errors, obj, "requested_at");
    let url = url(errors, obj);
    let status = match obj.get("status") {
        None => Some("open".to_owned()),
        Some(v) => literal(errors, v, &["status"], &["open", "pending", "filled"]),
    };
    let claimed_on_tracker = match obj.get("claimed_on_tracker") {
        None | Some(Value::Null) => Some(None),
        Some(Value::Bool(b)) => Some(Some(*b)),
        Some(_) => {
            errors.push(&["claimed_on_tracker"], "Input should be a valid boolean");
            None
        }
    };
    let reward = reward(errors, obj.get("reward"));
    let external_ids = external_ids(errors, obj.get("external_ids"));
    let evidence = evidence(errors, obj.get("evidence"));
    let reward = reward?;
    Some(RequestRow {
        source_item_id: source_item_id?,
        name: name?,
        url: url?,
        requested_at: requested_at?,
        status: status?,
        claimed_on_tracker: claimed_on_tracker?,
        reward_amount: reward.as_ref().map(|r| r.0.clone()),
        reward_unit: reward.map(|r| r.1),
        evidence: evidence?,
        external_ids: external_ids?,
    })
}

// ---------------------------------------------------------------- batches

fn contract_of(payload: &Value, message: &str) -> Result<String, IngestError> {
    let contract = payload.as_object().and_then(|o| o.get("contract"));
    match contract.and_then(Value::as_str) {
        Some(c) if SUPPORTED_CONTRACTS.contains(&c) => Ok(c.to_owned()),
        _ => Err(IngestError::new(422, "unsupported_contract", format!("Contract {} {message}", py_value_repr(contract)))
            .with("supported", json!(SUPPORTED_CONTRACTS))),
    }
}

/// The batch-level list: (items, errors so far).
fn batch_list<'a>(errors: &mut Errors, obj: &'a Map<String, Value>, key: &str) -> Option<&'a Vec<Value>> {
    match obj.get(key) {
        None => {
            errors.push(&[key], "Field required");
            None
        }
        Some(Value::Array(items)) if items.is_empty() => {
            errors.push(&[key], "List should have at least 1 item after validation, not 0");
            None
        }
        Some(Value::Array(items)) if items.len() > MAX_BATCH => {
            errors.push(&[key], format!("List should have at most {MAX_BATCH} items after validation, not {}", items.len()));
            None
        }
        Some(Value::Array(items)) => Some(items),
        Some(_) => {
            errors.push(&[key], "Input should be a valid list");
            None
        }
    }
}

fn finish_batch(errors: Errors) -> Result<(), IngestError> {
    if errors.is_empty() {
        return Ok(());
    }
    let mut out = Vec::new();
    errors.report(None, &mut out, &mut Vec::new());
    Err(IngestError::invalid("The batch is not valid.", out))
}

/// Every item, or every problem with them (duplicate ids included).
fn items<T>(
    raw: &[Value],
    noun: &str,
    validate: impl Fn(&Value, &mut Errors) -> Option<T>,
    id: impl Fn(&T) -> &str,
) -> Result<Vec<T>, IngestError> {
    let mut out = Vec::new();
    let mut errors = Vec::new();
    let mut seen_ids: Vec<(String, usize)> = Vec::new();
    for (i, item) in raw.iter().enumerate() {
        let mut e = Errors::default();
        let valid = validate(item, &mut e);
        if !e.is_empty() {
            let mut seen = Vec::new();
            e.report(Some(i), &mut errors, &mut seen);
            continue;
        }
        let Some(valid) = valid else { continue };
        if let Some((_, first)) = seen_ids.iter().find(|(s, _)| s == id(&valid)) {
            errors.push(json!({"index": i, "field": "source_item_id", "message": format!("duplicates {noun} {first} in this batch")}));
            continue;
        }
        seen_ids.push((id(&valid).to_owned(), i));
        out.push(valid);
    }
    if !errors.is_empty() {
        return Err(IngestError::invalid("The batch is not valid.", errors));
    }
    Ok(out)
}

pub struct SightingBatch {
    pub contract: String,
    pub checkpoint: Option<String>,
    pub sightings: Vec<SightingRow>,
}

/// Validate a whole batch of sightings.
pub fn parse_batch(payload: &Value) -> Result<SightingBatch, IngestError> {
    let contract = contract_of(payload, "is not supported.")?;
    let obj = payload.as_object().expect("has a contract");
    let mut errors = Errors::default();
    let checkpoint = string(&mut errors, obj, "checkpoint", false, 0, 1024);
    let list = batch_list(&mut errors, obj, "sightings");
    finish_batch(errors)?;
    let sightings = items(list.expect("valid"), "sighting", sighting, |s| &s.source_item_id)?;
    Ok(SightingBatch { contract, checkpoint, sightings })
}

pub struct RequestBatch {
    pub contract: String,
    pub requests: Vec<RequestRow>,
}

/// Validate a whole batch of requests.
pub fn parse_requests(payload: &Value) -> Result<RequestBatch, IngestError> {
    let contract = contract_of(payload, "has no requests.")?;
    let obj = payload.as_object().expect("has a contract");
    let mut errors = Errors::default();
    let list = batch_list(&mut errors, obj, "requests");
    finish_batch(errors)?;
    let requests = items(list.expect("valid"), "request", request, |r| &r.source_item_id)?;
    Ok(RequestBatch { contract, requests })
}

pub struct Withdrawal {
    pub contract: String,
    pub source_item_ids: Vec<String>,
    pub force: bool,
}

pub fn parse_withdrawal(payload: &Value) -> Result<Withdrawal, IngestError> {
    let contract = contract_of(payload, "has no withdrawals.")?;
    let obj = payload.as_object().expect("has a contract");
    let mut errors = Errors::default();
    let mut ids = Vec::new();
    if let Some(list) = batch_list(&mut errors, obj, "source_item_ids") {
        for (i, item) in list.iter().enumerate() {
            let at = vec!["source_item_ids".to_owned(), i.to_string()];
            match item {
                Value::String(s) if s.is_empty() => errors.push_owned(at, "String should have at least 1 character"),
                Value::String(s) if chars(s) > 255 => errors.push_owned(at, "String should have at most 255 characters"),
                Value::String(s) => ids.push(s.clone()),
                _ => errors.push_owned(at, "Input should be a valid string"),
            }
        }
    }
    let force = match obj.get("force") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => {
            errors.push(&["force"], "Input should be a valid boolean");
            false
        }
    };
    if !errors.is_empty() {
        let mut out = Vec::new();
        errors.report(None, &mut out, &mut Vec::new());
        return Err(IngestError::invalid("The withdrawal is not valid.", out));
    }
    Ok(Withdrawal { contract, source_item_ids: ids, force })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sighting_json(r: &SightingRow) -> Value {
        json!({"source_id": 1, "source_item_id": r.source_item_id, "raw_name": r.raw_name,
               "published_at": r.published_at, "url": r.url, "evidence": r.evidence, "external_ids": r.external_ids})
    }

    fn request_json(r: &RequestRow) -> Value {
        json!({"source_id": 1, "source_item_id": r.source_item_id, "name": r.name, "url": r.url,
               "requested_at": r.requested_at, "status": r.status, "claimed_on_tracker": r.claimed_on_tracker,
               "reward_amount": r.reward_amount, "reward_unit": r.reward_unit,
               "evidence": r.evidence, "external_ids": r.external_ids})
    }

    fn answer<T>(result: Result<T, IngestError>, ok: impl Fn(T) -> Value) -> Value {
        match result {
            Ok(v) => ok(v),
            Err(e) => json!({"status": e.status, "detail": e.detail}),
        }
    }

    #[test]
    fn matches_the_python_core() {
        let cases: Vec<Value> = serde_json::from_str(include_str!("../../tests/fixtures/ingest_golden.json")).unwrap();
        let mut failures = Vec::new();
        for case in &cases {
            let payload = &case["payload"];
            let got = match case["kind"].as_str().unwrap() {
                "sightings" => answer(parse_batch(payload), |b| {
                    json!({"ok": b.sightings.iter().map(sighting_json).collect::<Vec<_>>(), "checkpoint": b.checkpoint})
                }),
                "requests" => answer(parse_requests(payload), |b| {
                    json!({"ok": b.requests.iter().map(request_json).collect::<Vec<_>>(), "checkpoint": null})
                }),
                _ => answer(parse_withdrawal(payload), |w| {
                    json!({"ok": {"contract": w.contract, "source_item_ids": w.source_item_ids, "force": w.force}})
                }),
            };
            if got != case["result"] {
                let short = |v: &Value| v.to_string().chars().take(300).collect::<String>();
                failures.push(format!("{}\n  want {}\n  got  {}", short(payload), short(&case["result"]), short(&got)));
            }
        }
        assert!(failures.is_empty(), "{} of {} differ:\n{}", failures.len(), cases.len(), failures.join("\n"));
    }
}
