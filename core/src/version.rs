//! The core's version and the contract versions it supports
//! (the Python core's `enc0re.version`).

use serde_json::{json, Map, Value};

pub const CORE_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Release source contract versions the ingest API accepts.
pub const RELEASE_SOURCE_CONTRACTS: &[&str] = &["1.0"];

/// Contract name -> supported versions, oldest first.
pub fn contracts() -> Value {
    json!({
        "release_source": RELEASE_SOURCE_CONTRACTS,
        "completion_consumer": crate::consumers::CONTRACTS,
        "read_api": ["1.0", "1.1", "1.2", "1.3", "1.4"],
    })
}

/// Event type -> payload version, in the order the contract lists them.
pub const EVENT_TYPES: &[(&str, i64)] = &[
    ("claim.completed", 1),
    ("claim.created", 1),
    ("claim.canceled", 1),
    ("claim.expired", 1),
    ("claim.renewed", 1),
    ("tool.released", 1),
    ("forum.topic_published", 1),
    ("request.opened", 1),
    ("ops.error", 1),
    ("ops.claim_review", 1),
    ("ops.points_report", 1),
    ("ops.review_summary", 1),
];

/// GET /api/version for a signed-in member. Anyone else gets only `contracts`,
/// which doesn't tell a stranger what software or release this is.
pub fn version_info() -> Value {
    let events: Map<String, Value> =
        EVENT_TYPES.iter().map(|(name, v)| ((*name).to_owned(), json!([v]))).collect();
    let mut info = json!({
        "name": "Enc0re",
        "version": CORE_VERSION,
        "contracts": contracts(),
        "events": events,
    });
    if let Ok(revision) = std::env::var("ENC0RE_BUILD_REVISION")
        && !revision.is_empty() {
        info["revision"] = revision.into();
        info["modified"] =
            (std::env::var("ENC0RE_BUILD_MODIFIED").as_deref() == Ok("1")).into();
    }
    info
}
