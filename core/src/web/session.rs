//! The current session, CSRF protection, and permission extractors
//! (the Python core's `enc0re.web.deps`).

use axum::extract::{FromRequestParts, Request, State};
use axum::http::request::Parts;
use axum::http::{Method, StatusCode};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use serde_json::json;

use super::{cookies, AppState};
use crate::auth::sessions::{find_session, UserSession};
use crate::auth::{access, same_secret};
use crate::error::ApiError;
use crate::models::User;
use crate::settings;

pub const CSRF_HEADER: &str = "x-csrf-token";

/// Reachable while the group requires two-factor of a member who hasn't set it
/// up (/api/session takes no CurrentUser, so it stays open too).
const TWO_FACTOR_SETUP_PATHS: [&str; 2] = ["/api/auth/logout", "/api/account/two-factor"];

/// A signed-in member and their session.
#[derive(Clone, Debug)]
pub struct Authed {
    pub session: UserSession,
    pub user: User,
}

/// The request's session, loaded once by `load_session`.
#[derive(Clone, Debug)]
pub struct MaybeSession(pub Option<Authed>);

/// Look up the session cookie and keep the result in the request.
///
/// The lookup commits on its own (extending the session, or deleting an
/// expired one) before the handler runs; a failing handler doesn't undo it.
pub async fn load_session(
    State(state): State<AppState>,
    mut request: Request,
    next: Next,
) -> Response {
    let token = cookies::get(request.headers(), &state.config.session_cookie_name)
        .map(str::to_owned);
    let found = match token {
        None => Ok(None),
        Some(token) => lookup(&state, &token).await,
    };
    match found {
        Ok(authed) => {
            request.extensions_mut().insert(MaybeSession(authed));
            next.run(request).await
        }
        Err(err) => ApiError::from(err).into_response(),
    }
}

async fn lookup(state: &AppState, token: &str) -> sqlx::Result<Option<Authed>> {
    let mut tx = state.pool.begin().await?;
    let found = find_session(&mut tx, Some(token), state.config.session_days).await?;
    tx.commit().await?;
    Ok(found.map(|(session, user)| Authed { session, user }))
}

/// Unsafe requests must carry X-CSRF-Token. With a session it must equal the
/// session's token. Without one (login, first-run setup) any value is accepted:
/// a cross-site page can't set a custom header without a CORS preflight, which
/// this API never grants.
pub async fn csrf_protect(request: Request, next: Next) -> Response {
    if matches!(*request.method(), Method::GET | Method::HEAD | Method::OPTIONS) {
        return next.run(request).await;
    }
    let sent = request
        .headers()
        .get(CSRF_HEADER)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_owned();
    if sent.is_empty() {
        return ApiError::forbidden("Missing CSRF token.").into_response();
    }
    if let Some(MaybeSession(Some(authed))) = request.extensions().get::<MaybeSession>() {
        if !same_secret(&sent, &authed.session.csrf_token) {
            return ApiError::forbidden("Invalid CSRF token.").into_response();
        }
    }
    next.run(request).await
}

impl FromRequestParts<AppState> for MaybeSession {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, _: &AppState) -> Result<Self, ApiError> {
        Ok(parts.extensions.get::<MaybeSession>().cloned().unwrap_or(MaybeSession(None)))
    }
}

/// A signed-in member who may use the app (two-factor set up when required).
#[derive(Clone, Debug)]
pub struct CurrentUser(pub Authed);

impl FromRequestParts<AppState> for CurrentUser {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let MaybeSession(found) = MaybeSession::from_request_parts(parts, state).await?;
        let authed = found.ok_or_else(ApiError::unauthorized)?;
        // The router is nested under /api, so the original path is needed here.
        let path = parts
            .extensions
            .get::<axum::extract::OriginalUri>()
            .map(|u| u.path().to_owned())
            .unwrap_or_else(|| parts.uri.path().to_owned());
        let exempt = TWO_FACTOR_SETUP_PATHS.iter().any(|p| path.starts_with(p));
        if !exempt && two_factor_setup_required(&state.pool, &authed.user).await? {
            return Err(two_factor_setup_error());
        }
        Ok(CurrentUser(authed))
    }
}

/// A signed-in admin or manager.
#[derive(Clone, Debug)]
pub struct Manager(pub Authed);

impl FromRequestParts<AppState> for Manager {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let CurrentUser(authed) = CurrentUser::from_request_parts(parts, state).await?;
        if !authed.user.is_staff() {
            return Err(ApiError::forbidden("Staff permission required."));
        }
        Ok(Manager(authed))
    }
}

/// A signed-in admin.
#[derive(Clone, Debug)]
pub struct Admin(pub Authed);

impl FromRequestParts<AppState> for Admin {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let CurrentUser(authed) = CurrentUser::from_request_parts(parts, state).await?;
        if !authed.user.is_admin() {
            return Err(ApiError::forbidden("Admin permission required."));
        }
        Ok(Admin(authed))
    }
}

/// The group requires two-factor of this member and it isn't on yet.
pub async fn two_factor_setup_required<'e>(
    db: impl sqlx::PgExecutor<'e>,
    user: &User,
) -> sqlx::Result<bool> {
    if user.two_factor_enabled() {
        return Ok(false);
    }
    let level = settings::get_str(db, "auth.require_two_factor").await?;
    Ok(level == "everyone" || (level == "managers" && user.is_staff()))
}

fn two_factor_setup_error() -> ApiError {
    ApiError {
        status: StatusCode::FORBIDDEN,
        detail: json!({
            "code": "two_factor_setup_required",
            "message": "The group requires two-factor login: set it up on your Account page.",
        }),
        headers: Vec::new(),
    }
}

/// Serialize a sensitive mutation with account and session revocation: inside
/// the handler's transaction, take the member access lock, then check the
/// session and the member are still live (the Python core's `lock_live_session`).
pub async fn lock_live_session(
    tx: &mut sqlx::PgConnection,
    authed: &mut Authed,
    path: &str,
) -> Result<(), ApiError> {
    access::lock_member_access(tx).await?;
    let live: Option<i64> = sqlx::query_scalar(
        "SELECT id FROM user_session \
         WHERE id = $1 AND token_hash = $2 AND expires_at > clock_timestamp() \
         FOR KEY SHARE",
    )
    .bind(authed.session.id)
    .bind(&authed.session.token_hash)
    .fetch_optional(&mut *tx)
    .await?;
    if live.is_none() {
        return Err(ApiError::unauthorized());
    }
    let user = User::by_id(&mut *tx, authed.user.id).await?;
    let user = user.filter(|u| u.is_active).ok_or_else(ApiError::unauthorized)?;
    authed.user = user;
    let exempt = TWO_FACTOR_SETUP_PATHS.iter().any(|p| path.starts_with(p));
    if !exempt && two_factor_setup_required(&mut *tx, &authed.user).await? {
        return Err(two_factor_setup_error());
    }
    Ok(())
}

/// Recheck staff access after waiting for another account change to commit.
pub async fn lock_staff_access(
    tx: &mut sqlx::PgConnection,
    authed: &mut Authed,
) -> Result<(), ApiError> {
    access::lock_member_access(tx).await?;
    let user = User::by_id(&mut *tx, authed.user.id).await?;
    let user = user.filter(|u| u.is_active).ok_or_else(ApiError::unauthorized)?;
    if !user.is_staff() {
        return Err(ApiError::forbidden("Staff permission required."));
    }
    authed.user = user;
    Ok(())
}
