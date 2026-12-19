//! Route tables. One module per Python `enc0re.web.routes` module as it is ported.

mod auth;
mod blocks;
mod group;
mod catalog;
mod claims;
mod ingest;
mod labels;
mod members;
mod profile_body;
pub mod me;
mod meta;
mod releases;
mod requests;
mod review;
mod source_jobs;
mod sources;
mod tokens;
mod two_factor;

use axum::Router;

use super::AppState;

/// Routes under /api that use the session cookie (and CSRF on unsafe methods).
pub fn cookie_api() -> Router<AppState> {
    Router::new().merge(meta::router()).merge(auth::router())
        .merge(two_factor::router())
        .merge(tokens::router())
        .merge(catalog::router())
        .merge(claims::router())
        .merge(sources::router())
        .merge(releases::router())
        .merge(requests::router())
        .merge(source_jobs::router())
        .merge(review::router())
        .merge(labels::router())
        .merge(blocks::router())
        .merge(members::router())
        .merge(group::router())
}

/// Bearer-token APIs (read API, ingest, source jobs): no cookie, no CSRF.
pub fn token_api() -> Router<AppState> {
    Router::new().merge(ingest::router()).merge(source_jobs::adapter_router())
}
