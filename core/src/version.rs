//! The core's version and the contract versions it supports
//! (the Python core's `enc0re.version`).

use serde_json::{json, Map, Value};

pub const CORE_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Release source contract versions the ingest API accepts.
pub const RELEASE_SOURCE_CONTRACTS: &[&str] = &["1.0"];

/// Contract name -> supported versions, oldest first.
pub fn contracts() -> Value {
    json!({
        "extension": ["1.0"],
        "release_source": RELEASE_SOURCE_CONTRACTS,
        "completion_consumer": ["1.0", "1.1", "1.2"],
        "read_api": ["1.0", "1.1", "1.2"],
    })
}

/// Event type -> (payload version, consumer contract version that introduced it).
pub const EVENT_TYPES: &[(&str, i64, &str)] = &[
    ("claim.completed", 1, "1.0"),
    ("claim.created", 1, "1.0"),
    ("claim.canceled", 1, "1.0"),
    ("claim.expired", 1, "1.0"),
    ("claim.renewed", 1, "1.0"),
    ("tool.released", 1, "1.0"),
    ("forum.topic_published", 1, "1.0"),
    ("request.opened", 1, "1.0"),
    ("ops.error", 1, "1.1"),
    ("ops.claim_review", 1, "1.1"),
    ("ops.points_report", 1, "1.1"),
    ("ops.review_summary", 1, "1.2"),
];

/// GET /api/version.
pub fn version_info() -> Value {
    let events: Map<String, Value> =
        EVENT_TYPES.iter().map(|(name, v, _)| ((*name).to_owned(), json!([v]))).collect();
    let mut info = json!({
        "name": "Enc0re",
        "version": CORE_VERSION,
        "contracts": contracts(),
        "events": events,
    });
    if let Ok(revision) = std::env::var("ENC0RE_BUILD_REVISION") {
        if !revision.is_empty() {
            info["revision"] = revision.into();
            info["modified"] =
                (std::env::var("ENC0RE_BUILD_MODIFIED").as_deref() == Ok("1")).into();
        }
    }
    info
}
