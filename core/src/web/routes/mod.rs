//! Route tables. One module per Python `enc0re.web.routes` module as it is ported.

mod activity;
mod auth;
mod blocks;
pub(crate) mod branding;
mod checklists;
mod consumer_api;
mod consumers;
mod forum;
mod contribution;
mod group;
mod catalog;
mod claims;
mod ingest;
mod labels;
mod logs;
mod inbox;
mod members;
mod profile_body;
mod read_api;
pub mod me;
mod meta;
mod ops;
mod overview;
mod releases;
mod requests;
mod review;
mod source_jobs;
mod sources;
mod stats;
mod suggestion_removals;
mod suggestions;
mod tool_files;
mod tools;
mod theming;
mod tokens;
mod two_factor;
mod worker_status;

use axum::Router;

use super::AppState;

/// The CSS files under /media/css/ (no CSRF; the session only for personal CSS).
pub fn stylesheet_routes() -> Router<AppState> {
    theming::media_router()
}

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
        .merge(consumers::router())
        .merge(labels::router())
        .merge(blocks::router())
        .merge(activity::router())
        .merge(stats::router())
        .merge(inbox::router())
        .merge(overview::router())
        .merge(worker_status::router())
        .merge(ops::router())
        .merge(logs::router())
        .merge(suggestions::router())
        .merge(suggestion_removals::router())
        .merge(checklists::router())
        .merge(contribution::router())
        .merge(tools::router())
        .merge(tool_files::router())
        .merge(forum::router())
        .merge(members::router())
        .merge(group::router())
        .merge(branding::router())
        .merge(theming::router())
}

/// Bearer-token APIs (read API, ingest, source jobs): no cookie, no CSRF.
pub fn token_api() -> Router<AppState> {
    Router::new().merge(read_api::router()).merge(ingest::router()).merge(consumer_api::router()).merge(source_jobs::adapter_router())
}
