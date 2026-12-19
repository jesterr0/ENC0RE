//! GET /api/health and GET /api/version.

use axum::routing::get;
use axum::{Json, Router};
use serde_json::{json, Value};

use crate::version::version_info;
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new().route("/health", get(health)).route("/version", get(version))
}

async fn health() -> Json<Value> {
    Json(json!({"status": "ok"}))
}

/// Public: the core version and the extension contract versions it supports.
async fn version() -> Json<Value> {
    Json(version_info())
}
