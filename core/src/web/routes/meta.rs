//! GET /api/health and GET /api/version.

use axum::routing::get;
use axum::{Json, Router};
use serde_json::{json, Value};

use crate::version::{contracts, version_info};
use crate::web::session::MaybeSession;
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new().route("/health", get(health)).route("/version", get(version))
}

async fn health() -> Json<Value> {
    Json(json!({"status": "ok"}))
}

/// Public: the extension contract versions the core supports. Its name, version,
/// build and event types are for signed-in members.
async fn version(MaybeSession(session): MaybeSession) -> Json<Value> {
    Json(match session {
        Some(_) => version_info(),
        None => json!({"contracts": contracts()}),
    })
}
