//! Two-factor login on the Account page, and an admin's reset
//! (the Python core's `enc0re.web.routes.two_factor`, docs/scope/two-factor.md).
//!
//! Every route under /api/account/two-factor stays reachable while the group
//! requires two-factor of a member who hasn't set it up.

use axum::extract::State;
use axum::http::header::RETRY_AFTER;
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::auth::access::revoke_member_credentials;
use crate::auth::passwords::verify_password;
use crate::auth::sessions::rotate_session_token;
use crate::auth::totp;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::User;
use crate::settings;
use crate::web::extract::{blocking, Body, ClientAddr, FullPath, PathParams};
use crate::web::session::{lock_live_session, Admin, CurrentUser};
use crate::web::{cookies, AppState};

pub fn router() -> Router<AppState> {
    Router::new()
        .route(
            "/account/two-factor",
            get(get_two_factor).post(start_two_factor).delete(turn_off_two_factor),
        )
        .route("/account/two-factor/confirm", post(confirm_two_factor))
        .route("/account/two-factor/recovery-codes", post(renew_recovery_codes))
        .route("/members/{user_id}/two-factor/reset", post(reset_member_two_factor))
}

#[derive(Serialize)]
struct TwoFactorOut {
    enabled: bool,
    enabled_at: Option<DateTime<Utc>>,
    recovery_codes_left: i64,
    /// The account page warns below this many.
    recovery_codes_low: i64,
    /// The group requires it of this member (so it can't be turned off).
    required: bool,
}

#[derive(Deserialize)]
struct PasswordIn {
    password: String,
}

#[derive(Deserialize)]
struct ConfirmIn {
    code: String,
}

#[derive(Deserialize)]
struct PasswordCodeIn {
    password: String,
    /// An authenticator code, or (to turn it off) a recovery code.
    code: String,
}

/// Shown while setting up: the key as a QR code and as text.
#[derive(Serialize)]
struct EnrolmentOut {
    secret: String,
    uri: String,
    qr_svg: String,
}

/// Shown once.
#[derive(Serialize)]
struct RecoveryCodesOut {
    recovery_codes: Vec<String>,
    status: TwoFactorOut,
}

fn check_lengths(password: Option<&str>, code: Option<&str>) -> ApiResult<()> {
    let mut errors = ValidationErrors::default();
    if password.is_some_and(|p| p.chars().count() > 1024) {
        errors.push(&["body", "password"], "string_too_long", "String should have at most 1024 characters");
    }
    if code.is_some_and(|c| c.chars().count() > 32) {
        errors.push(&["body", "code"], "string_too_long", "String should have at most 32 characters");
    }
    errors.finish()
}

async fn required_for(db: &mut PgConnection, user: &User) -> sqlx::Result<bool> {
    let level = settings::get_str(&mut *db, "auth.require_two_factor").await?;
    Ok(level == "everyone" || (level == "managers" && user.is_staff()))
}

async fn status_of(db: &mut PgConnection, user: &User) -> sqlx::Result<TwoFactorOut> {
    Ok(TwoFactorOut {
        enabled: user.two_factor_enabled(),
        enabled_at: user.totp_enabled_at,
        recovery_codes_left: totp::recovery_codes_left(db, user.id).await?,
        recovery_codes_low: totp::RECOVERY_LOW,
        required: required_for(db, user).await?,
    })
}

/// Confirm the member's password; failures count on the login limit.
async fn check_password(state: &AppState, address: &str, user: &User, password: &str) -> ApiResult<()> {
    let limiter = &state.login_limiter;
    if limiter.retry_after(address).is_some() {
        return Err(ApiError::new(StatusCode::TOO_MANY_REQUESTS, "Too many failed attempts."));
    }
    let hash = user.password_hash.clone();
    let password = password.to_owned();
    if !blocking(move || verify_password(Some(&hash), &password)).await? {
        limiter.fail(address);
        return Err(ApiError::forbidden("That password isn't right."));
    }
    Ok(())
}

fn factor_key(state: &AppState, user: &User) -> ApiResult<String> {
    let key = format!("two-factor-maintenance:{}", user.id);
    if let Some(wait) = state.login_limiter.retry_after(&key) {
        return Err(ApiError::new(
            StatusCode::TOO_MANY_REQUESTS,
            "Too many verification attempts. Try again later.",
        )
        .with_header(RETRY_AFTER, &wait.to_string()));
    }
    Ok(key)
}

async fn check_factor(
    state: &AppState,
    db: &mut PgConnection,
    user: &mut User,
    code: &str,
    recovery: bool,
) -> ApiResult<()> {
    let key = factor_key(state, user)?;
    let ok = if recovery {
        totp::check_second_factor(db, user, code).await?
    } else {
        totp::is_code(code) && totp::check_code(db, user, code).await?
    };
    if !ok {
        state.login_limiter.fail(&key);
        return Err(ApiError::forbidden("That code isn't right."));
    }
    state.login_limiter.clear(&key);
    Ok(())
}

async fn get_two_factor(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
) -> ApiResult<Json<TwoFactorOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(status_of(&mut db, &authed.user).await?))
}

/// Step 1: a new key, kept as pending until a code from it is confirmed.
async fn start_two_factor(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    ClientAddr(address): ClientAddr,
    FullPath(path): FullPath,
    Body(body): Body<PasswordIn>,
) -> ApiResult<Json<EnrolmentOut>> {
    check_lengths(Some(&body.password), None)?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    let user = &authed.user;
    if user.two_factor_enabled() {
        return Err(ApiError::conflict("Two-factor login is already on."));
    }
    check_password(&state, &address, user, &body.password).await?;
    let secret = totp::new_secret();
    sqlx::query("UPDATE app_user SET totp_pending_secret = $2 WHERE id = $1")
        .bind(user.id)
        .bind(&secret)
        .execute(&mut *tx)
        .await?;
    let site_name = settings::get(&mut *tx, "branding.site_name").await?;
    let issuer = match site_name.as_str().filter(|s| !s.is_empty()) {
        Some(name) => name.to_owned(),
        None => settings::get_str(&mut *tx, "group.name").await?,
    };
    let issuer = if issuer.is_empty() { "Enc0re".to_owned() } else { issuer };
    let uri = totp::otpauth_uri(&secret, &user.username, &issuer);
    tx.commit().await?;
    let qr_svg = totp::qr_svg(&uri);
    Ok(Json(EnrolmentOut { secret, uri, qr_svg }))
}

/// Step 2: a code from the pending key turns two-factor on. Other sessions end.
async fn confirm_two_factor(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    FullPath(path): FullPath,
    Body(body): Body<ConfirmIn>,
) -> ApiResult<Response> {
    check_lengths(None, Some(&body.code))?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if authed.user.two_factor_enabled() {
        return Err(ApiError::conflict("Two-factor login is already on."));
    }
    let Some(pending) = authed.user.totp_pending_secret.clone() else {
        return Err(ApiError::conflict("Start the setup again."));
    };
    let key = factor_key(&state, &authed.user)?;
    let Some(step) = totp::matching_step(&pending, &body.code, None, totp::current_step()) else {
        state.login_limiter.fail(&key);
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "That code doesn't match. Check the time on your device and try the newest code.",
        ));
    };
    state.login_limiter.clear(&key);
    let codes = totp::turn_on(&mut tx, &mut authed.user, step).await?;
    revoke_member_credentials(&mut tx, &mut authed.user, Some(authed.session.id)).await?;
    let token = rotate_session_token(&mut tx, authed.session.id).await?;
    let status = status_of(&mut tx, &authed.user).await?;
    tx.commit().await?;
    let mut headers = HeaderMap::new();
    cookies::set_session(&mut headers, &state.config, &token);
    Ok((headers, Json(RecoveryCodesOut { recovery_codes: codes, status })).into_response())
}

/// New recovery codes; the old ones stop working.
async fn renew_recovery_codes(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    ClientAddr(address): ClientAddr,
    FullPath(path): FullPath,
    Body(body): Body<PasswordCodeIn>,
) -> ApiResult<Json<RecoveryCodesOut>> {
    check_lengths(Some(&body.password), Some(&body.code))?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.two_factor_enabled() {
        return Err(ApiError::conflict("Two-factor login is off."));
    }
    check_password(&state, &address, &authed.user, &body.password).await?;
    check_factor(&state, &mut tx, &mut authed.user, &body.code, false).await?;
    let codes = totp::new_recovery_codes(&mut tx, authed.user.id).await?;
    let status = status_of(&mut tx, &authed.user).await?;
    tx.commit().await?;
    Ok(Json(RecoveryCodesOut { recovery_codes: codes, status }))
}

async fn turn_off_two_factor(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    ClientAddr(address): ClientAddr,
    FullPath(path): FullPath,
    Body(body): Body<PasswordCodeIn>,
) -> ApiResult<Json<TwoFactorOut>> {
    check_lengths(Some(&body.password), Some(&body.code))?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.two_factor_enabled() {
        return Err(ApiError::conflict("Two-factor login is off."));
    }
    if required_for(&mut tx, &authed.user).await? {
        return Err(ApiError::conflict("The group requires two-factor login for your account."));
    }
    check_password(&state, &address, &authed.user, &body.password).await?;
    check_factor(&state, &mut tx, &mut authed.user, &body.code, true).await?;
    totp::turn_off(&mut tx, &mut authed.user).await?;
    revoke_member_credentials(&mut tx, &mut authed.user, Some(authed.session.id)).await?;
    let status = status_of(&mut tx, &authed.user).await?;
    tx.commit().await?;
    Ok(Json(status))
}

/// A lost device: turn the member's two-factor off and sign them out everywhere.
/// They set it up again at their next login if the group requires it.
async fn reset_member_two_factor(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams(user_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let mut user = User::by_id(&mut *tx, user_id)
        .await?
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Member not found."))?;
    if !user.two_factor_enabled() {
        return Err(ApiError::conflict("Two-factor login is off for this member."));
    }
    totp::turn_off(&mut tx, &mut user).await?;
    revoke_member_credentials(&mut tx, &mut user, None).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "member.two_factor_reset", Target::member(&user))
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
