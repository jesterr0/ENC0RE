//! HTTP server: the JSON API under /api, media, the guide, and the built
//! frontend everywhere else (the Python core's `enc0re.web.app`).

pub mod client;
pub mod cookies;
pub mod extract;
pub mod headers;
pub mod limiter;
pub mod pyval;
pub mod routes;
pub mod session;
pub mod static_files;

use std::net::SocketAddr;
use std::sync::Arc;

use axum::extract::DefaultBodyLimit;
use axum::{middleware, Router};
use sqlx::PgPool;

use crate::config::Config;
use limiter::FailureLimiter;

/// Largest request body: matches the largest supported upload.
pub const MAX_BODY_BYTES: usize = 4 * 1024 * 1024;

#[derive(Clone)]
pub struct AppState {
    pub config: Arc<Config>,
    pub pool: PgPool,
    pub login_limiter: Arc<FailureLimiter>,
    pub reset_request_limiter: Arc<FailureLimiter>,
}

impl AppState {
    pub fn new(config: Config, pool: PgPool) -> Self {
        Self {
            config: Arc::new(config),
            pool,
            login_limiter: Arc::new(FailureLimiter::new(
                limiter::LOGIN_FAILURES,
                limiter::LOGIN_WINDOW,
                "failed attempts",
            )),
            reset_request_limiter: Arc::new(FailureLimiter::new(
                limiter::RESET_REQUESTS,
                limiter::RESET_REQUEST_WINDOW,
                "password reset requests",
            )),
        }
    }
}

pub fn app(state: AppState) -> Router {
    // The cookie API: session loaded once per request, CSRF checked on unsafe methods.
    let cookie_api = routes::cookie_api()
        .layer(middleware::from_fn_with_state(state.clone(), session::csrf_protect))
        .layer(middleware::from_fn_with_state(state.clone(), session::load_session));

    let mut router = Router::new()
        .nest("/api", cookie_api)
        .merge(routes::token_api())
        // /media/css/... before /media/{name}; personal stylesheets need the session.
        .merge(
            routes::stylesheet_routes()
                .layer(middleware::from_fn_with_state(state.clone(), session::load_session)),
        )
        .merge(static_files::media_routes());
    if let Some(docs) = static_files::docs_routes(&state) {
        router = router.merge(
            docs.layer(middleware::from_fn_with_state(state.clone(), session::load_session)),
        );
    }
    router
        .fallback(static_files::frontend)
        .layer(DefaultBodyLimit::max(MAX_BODY_BYTES))
        .layer(middleware::from_fn(headers::security_headers))
        .with_state(state)
}

pub async fn serve(config: Config, pool: PgPool, addr: SocketAddr) -> anyhow::Result<()> {
    let state = AppState::new(config, pool);
    let listener = tokio::net::TcpListener::bind(addr).await?;
    tracing::info!("listening on http://{addr}");
    axum::serve(listener, app(state).into_make_service_with_connect_info::<SocketAddr>())
        .with_graceful_shutdown(shutdown_signal())
        .await?;
    Ok(())
}

pub async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        if let Ok(mut sig) =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
        {
            sig.recv().await;
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => {},
        () = terminate => {},
    }
}
