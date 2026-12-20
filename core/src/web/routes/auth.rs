//! First-run setup, login (with two-factor), logout, the current session,
//! account email and password, invites and password-reset links
//! (the Python core's `enc0re.web.routes.auth`).

use axum::extract::{Path, State};
use axum::http::header::RETRY_AFTER;
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post, put};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sqlx::PgConnection;

use super::me::{me_out, MeOut};
use crate::activity::{self, Target};
use crate::auth::access::{end_member_logins, lock_member_access, revoke_member_credentials};
use crate::auth::links::{consume_link, find_usable_link, set_used_by};
use crate::auth::passwords::{hash_password, needs_rehash, password_problem, verify_password};
use crate::auth::sessions::{create_session, end_session};
use crate::auth::totp::{check_second_factor, create_challenge, find_challenge};
use crate::auth::same_secret;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::{valid_email, valid_username, Role, User, USER_COLUMNS};
use crate::settings;
use crate::web::extract::{blocking, Body, ClientAddr, FullPath};
use crate::web::limiter::FailureLimiter;
use crate::web::session::{lock_live_session, Authed, CurrentUser, MaybeSession};
use crate::web::{cookies, AppState};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/session", get(get_session))
        .route("/setup", post(first_run_setup))
        .route("/auth/login", post(login))
        .route("/auth/reset-request", post(request_password_reset))
        .route("/auth/login/two-factor", post(login_two_factor))
        .route("/auth/logout", post(logout))
        .route("/account/email", get(get_contact_email).put(update_contact_email))
        .route("/account/password", put(change_password))
        .route("/links/{token}", get(link_info))
        .route("/invites/accept/{token}", post(accept_invite))
        .route("/password-reset/{token}", post(reset_password))
}

const BAD_LOGIN: &str = "Invalid username or password.";
const LINK_GONE: &str = "This link is invalid, already used, or expired. Ask staff for a new one.";

/// The password was right and the member has two-factor on: send a code with
/// this challenge to POST /api/auth/login/two-factor. No session yet.
#[derive(Serialize)]
struct ChallengeOut {
    two_factor: bool,
    challenge: String,
}

fn challenge_response(challenge: String) -> Response {
    Json(ChallengeOut { two_factor: true, challenge }).into_response()
}

/// Everything the frontend needs on load. Never fails for anonymous visitors.
async fn get_session(
    State(state): State<AppState>,
    MaybeSession(session): MaybeSession,
) -> ApiResult<Json<MeOut>> {
    let mut db = state.pool.acquire().await?;
    let (user, csrf) = match &session {
        Some(a) => (Some(&a.user), Some(a.session.csrf_token.clone())),
        None => (None, None),
    };
    Ok(Json(me_out(&mut db, user, csrf).await?))
}

/// Start a session for `user` in `tx`, commit, set the cookie, and answer as /session does.
async fn signed_in(
    state: &AppState,
    mut tx: sqlx::Transaction<'static, sqlx::Postgres>,
    user: &User,
    status: StatusCode,
) -> ApiResult<Response> {
    let (token, session) = create_session(&mut tx, user, state.config.session_days).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    let user = User::by_id(&mut *db, user.id).await?.ok_or_else(ApiError::unauthorized)?;
    let body = me_out(&mut db, Some(&user), Some(session.csrf_token)).await?;
    let mut headers = HeaderMap::new();
    cookies::set_session(&mut headers, &state.config, &token);
    Ok((status, headers, Json(body)).into_response())
}

fn check_limit(limiter: &FailureLimiter, key: &str) -> ApiResult<()> {
    if let Some(wait) = limiter.retry_after(key) {
        let minutes = wait.div_ceil(60);
        let plural = if minutes == 1 { "" } else { "s" };
        return Err(ApiError::new(
            StatusCode::TOO_MANY_REQUESTS,
            format!("Too many failed logins. Try again in {minutes} minute{plural}."),
        )
        .with_header(RETRY_AFTER, &wait.to_string()));
    }
    Ok(())
}

fn unprocessable(message: impl Into<String>) -> ApiError {
    ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, message)
}

fn max_len(errors: &mut ValidationErrors, field: &str, value: &str, max: usize) {
    if value.chars().count() > max {
        errors.push(
            &["body", field],
            "string_too_long",
            format!("String should have at most {max} characters"),
        );
    }
}

fn username_pattern(errors: &mut ValidationErrors, value: &str) {
    if !valid_username(value) {
        errors.push(
            &["body", "username"],
            "string_pattern_mismatch",
            "String should match pattern '^[A-Za-z0-9_.-]{2,64}$'",
        );
    }
}

async fn insert_user(
    db: &mut PgConnection,
    username: &str,
    password_hash: &str,
    role: &str,
) -> sqlx::Result<User> {
    sqlx::query_as(&format!(
        "INSERT INTO app_user (username, password_hash, role) VALUES ($1, $2, $3) \
         RETURNING {USER_COLUMNS}"
    ))
    .bind(username)
    .bind(password_hash)
    .bind(role)
    .fetch_one(db)
    .await
}

// ---------------------------------------------------------------- setup and login

#[derive(Deserialize)]
struct SetupIn {
    #[serde(default)]
    setup_token: String,
    group_name: String,
    username: String,
    password: String,
}

/// Create the first Admin. Disabled once any user exists.
async fn first_run_setup(
    State(state): State<AppState>,
    Body(body): Body<SetupIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "setup_token", &body.setup_token, 512);
    if body.group_name.is_empty() {
        errors.push(&["body", "group_name"], "string_too_short", "String should have at least 1 character");
    }
    max_len(&mut errors, "group_name", &body.group_name, 100);
    username_pattern(&mut errors, &body.username);
    errors.finish()?;

    let mut tx = state.pool.begin().await?;
    // Serialize concurrent setup attempts; the loser sees needs_setup == false.
    lock_member_access(&mut tx).await?;
    let any_user: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM app_user)").fetch_one(&mut *tx).await?;
    if any_user {
        return Err(ApiError::conflict("Setup has already been completed."));
    }
    let expected = &state.config.setup_token;
    if expected.is_empty() || !same_secret(expected, &body.setup_token) {
        return Err(ApiError::forbidden("Browser setup requires the operator setup token."));
    }
    if let Some(problem) = password_problem(&body.password) {
        return Err(unprocessable(problem));
    }
    let password = body.password.clone();
    let hash = blocking(move || hash_password(&password)).await?;
    let user = insert_user(&mut tx, &body.username, &hash, "admin").await?;
    activity::record_plain(&mut tx, None, "member.admin_created", Target::member(&user)).await?;
    settings::set(&mut *tx, "group.name", &json!(body.group_name.trim()), Some(user.id)).await?;
    signed_in(&state, tx, &user, StatusCode::CREATED).await
}

#[derive(Deserialize)]
struct LoginIn {
    username: String,
    password: String,
}

async fn login(
    State(state): State<AppState>,
    ClientAddr(address): ClientAddr,
    Body(body): Body<LoginIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "username", &body.username, 64);
    max_len(&mut errors, "password", &body.password, 1024);
    errors.finish()?;
    // Failed logins are limited per client address; checked before hashing,
    // so a blocked address costs no Argon2 work either.
    let limiter = &state.login_limiter;
    check_limit(limiter, &address)?;

    let user = User::by_username(&state.pool, &body.username).await?;
    let verified_hash = user.as_ref().map(|u| u.password_hash.clone());
    let password = body.password.clone();
    let candidate = verified_hash.clone();
    let ok = blocking(move || verify_password(candidate.as_deref(), &password)).await?;
    let Some(user) = user.filter(|u| ok && u.is_active) else {
        limiter.fail(&address);
        return Err(ApiError::unauthorized_with(BAD_LOGIN));
    };

    let mut tx = state.pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let user = User::by_id(&mut *tx, user.id).await?;
    let Some(user) =
        user.filter(|u| Some(&u.password_hash) == verified_hash.as_ref() && u.is_active)
    else {
        return Err(ApiError::unauthorized_with(BAD_LOGIN));
    };
    if needs_rehash(&user.password_hash) {
        let password = body.password.clone();
        let hash = blocking(move || hash_password(&password)).await?;
        sqlx::query("UPDATE app_user SET password_hash = $2 WHERE id = $1")
            .bind(user.id)
            .bind(hash)
            .execute(&mut *tx)
            .await?;
    }
    if user.two_factor_enabled() {
        // The address's failures are cleared only once the code is right too, so a
        // known password can't reset the count between code guesses.
        let challenge = create_challenge(&mut tx, user.id).await?;
        tx.commit().await?;
        return Ok(challenge_response(challenge));
    }
    limiter.clear(&address);
    signed_in(&state, tx, &user, StatusCode::OK).await
}

#[derive(Deserialize)]
struct ResetRequestIn {
    username: String,
}

/// Ask the Admins for a reset link (they send it themselves; nothing is emailed).
///
/// The answer is the same whether or not the account exists, so it can't be
/// used to find usernames. Every request counts against the address's limit.
async fn request_password_reset(
    State(state): State<AppState>,
    ClientAddr(address): ClientAddr,
    Body(body): Body<ResetRequestIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "username", &body.username, 64);
    errors.finish()?;
    let limiter = &state.reset_request_limiter;
    if let Some(wait) = limiter.retry_after(&address) {
        return Err(ApiError::new(
            StatusCode::TOO_MANY_REQUESTS,
            "Too many reset requests. Try again later.",
        )
        .with_header(RETRY_AFTER, &wait.to_string()));
    }
    limiter.fail(&address);
    // A repeat keeps the first time, so Admins see how long they've been waiting.
    sqlx::query(
        "UPDATE app_user SET reset_requested_at = now() \
         WHERE lower(username) = lower($1) AND is_active AND reset_requested_at IS NULL",
    )
    .bind(body.username.trim())
    .execute(&state.pool)
    .await?;
    Ok((StatusCode::ACCEPTED, Json(Value::Null)).into_response())
}

#[derive(Deserialize)]
struct TwoFactorLoginIn {
    challenge: String,
    code: String,
}

/// The second step of a login: an authenticator code or a recovery code.
/// A wrong code counts as a failed login for the address and for the account.
async fn login_two_factor(
    State(state): State<AppState>,
    ClientAddr(address): ClientAddr,
    Body(body): Body<TwoFactorLoginIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "challenge", &body.challenge, 128);
    max_len(&mut errors, "code", &body.code, 32);
    errors.finish()?;
    let limiter = &state.login_limiter;
    check_limit(limiter, &address)?;

    let mut tx = state.pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let Some((challenge, mut user)) = find_challenge(&mut tx, &body.challenge).await? else {
        tx.commit().await?; // keep the deletion of a spent or expired challenge
        return Err(ApiError::new(
            StatusCode::GONE,
            "This sign-in has expired. Enter your password again.",
        ));
    };
    let account = format!("user:{}", user.id);
    check_limit(limiter, &account)?;
    if !check_second_factor(&mut tx, &mut user, &body.code).await? {
        sqlx::query("UPDATE login_challenge SET attempts = attempts + 1 WHERE id = $1")
            .bind(challenge.id)
            .execute(&mut *tx)
            .await?;
        limiter.fail(&address);
        limiter.fail(&account);
        tx.commit().await?; // the attempt counts even though the request fails
        return Err(ApiError::unauthorized_with("That code isn't right."));
    }
    sqlx::query("DELETE FROM login_challenge WHERE id = $1")
        .bind(challenge.id)
        .execute(&mut *tx)
        .await?;
    limiter.clear(&address);
    limiter.clear(&account);
    signed_in(&state, tx, &user, StatusCode::OK).await
}

async fn logout(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Response> {
    let mut db = state.pool.acquire().await?;
    end_session(&mut db, authed.session.id).await?;
    let mut headers = HeaderMap::new();
    cookies::clear_session(&mut headers, &state.config);
    Ok((StatusCode::NO_CONTENT, headers).into_response())
}

// ---------------------------------------------------------------- account

#[derive(Serialize)]
struct ContactEmailOut {
    email: Option<String>,
}

#[derive(Deserialize)]
struct ContactEmailIn {
    email: Option<String>,
    current_password: String,
}

#[derive(Deserialize)]
struct ChangePasswordIn {
    current_password: String,
    new_password: String,
}

/// Inside `tx`: the session must still be live, then the password must be right.
async fn confirm_account_password(
    state: &AppState,
    tx: &mut PgConnection,
    authed: &mut Authed,
    path: &str,
    address: &str,
    password: &str,
) -> ApiResult<()> {
    lock_live_session(tx, authed, path).await?;
    let limiter = &state.login_limiter;
    check_limit(limiter, address)?;
    let hash = authed.user.password_hash.clone();
    let password = password.to_owned();
    let ok = password.chars().count() <= 1024
        && blocking(move || verify_password(Some(&hash), &password)).await?;
    if !ok {
        limiter.fail(address);
        return Err(ApiError::forbidden("That password isn't right."));
    }
    Ok(())
}

async fn get_contact_email(CurrentUser(authed): CurrentUser) -> Json<ContactEmailOut> {
    Json(ContactEmailOut { email: authed.user.email })
}

async fn update_contact_email(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    ClientAddr(address): ClientAddr,
    FullPath(path): FullPath,
    Body(body): Body<ContactEmailIn>,
) -> ApiResult<Json<ContactEmailOut>> {
    if let Some(email) = &body.email {
        let mut errors = ValidationErrors::default();
        max_len(&mut errors, "email", email, 254);
        if !valid_email(email) {
            errors.push(
                &["body", "email"],
                "string_pattern_mismatch",
                "String should match pattern '^[^\\s@\\x00]+@[^\\s@\\x00]+\\.[^\\s@\\x00]+$'",
            );
        }
        errors.finish()?;
    }
    let mut tx = state.pool.begin().await?;
    confirm_account_password(&state, &mut tx, &mut authed, &path, &address, &body.current_password)
        .await?;
    let user = &mut authed.user;
    if body.email != user.email {
        sqlx::query("UPDATE app_user SET email = $2 WHERE id = $1")
            .bind(user.id)
            .bind(&body.email)
            .execute(&mut *tx)
            .await?;
        user.email = body.email.clone();
        activity::record_plain(&mut tx, Some(user), "member.email_changed", Target::member(user))
            .await?;
    }
    tx.commit().await?;
    Ok(Json(ContactEmailOut { email: authed.user.email }))
}

async fn change_password(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    ClientAddr(address): ClientAddr,
    FullPath(path): FullPath,
    Body(body): Body<ChangePasswordIn>,
) -> ApiResult<StatusCode> {
    if let Some(problem) = password_problem(&body.new_password) {
        return Err(unprocessable(problem));
    }
    let mut tx = state.pool.begin().await?;
    confirm_account_password(&state, &mut tx, &mut authed, &path, &address, &body.current_password)
        .await?;
    let password = body.new_password.clone();
    let hash = blocking(move || hash_password(&password)).await?;
    sqlx::query("UPDATE app_user SET password_hash = $2 WHERE id = $1")
        .bind(authed.user.id)
        .bind(&hash)
        .execute(&mut *tx)
        .await?;
    authed.user.password_hash = hash;
    end_member_logins(&mut tx, &mut authed.user, Some(authed.session.id)).await?;
    let user = &authed.user;
    activity::record_plain(&mut tx, Some(user), "member.password_changed", Target::member(user))
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- one-time links

#[derive(Serialize)]
struct LinkInfoOut {
    kind: String,
    role: Option<String>,
    username: Option<String>,
    group_name: String,
}

/// What a link is for, so the page can show the right form. Doesn't consume it.
async fn link_info(
    State(state): State<AppState>,
    Path(token): Path<String>,
) -> ApiResult<Json<LinkInfoOut>> {
    let mut db = state.pool.acquire().await?;
    let link = find_usable_link(&mut db, &token)
        .await?
        .ok_or_else(|| ApiError::new(StatusCode::GONE, LINK_GONE))?;
    let username = match link.user_id {
        Some(id) => User::by_id(&mut *db, id).await?.map(|u| u.username),
        None => None,
    };
    Ok(Json(LinkInfoOut {
        kind: link.kind,
        role: link.role,
        username,
        group_name: settings::get_str(&mut *db, "group.name").await?,
    }))
}

#[derive(Deserialize)]
struct AcceptInviteIn {
    username: String,
    password: String,
}

async fn accept_invite(
    State(state): State<AppState>,
    Path(token): Path<String>,
    Body(body): Body<AcceptInviteIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    username_pattern(&mut errors, &body.username);
    errors.finish()?;
    if let Some(problem) = password_problem(&body.password) {
        return Err(unprocessable(problem));
    }
    let mut tx = state.pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let link = consume_link(&mut tx, &token, "invite")
        .await?
        .ok_or_else(|| ApiError::new(StatusCode::GONE, LINK_GONE))?;
    if User::by_username(&mut *tx, &body.username).await?.is_some() {
        // Returning an error rolls back the transaction, so the invite stays usable.
        return Err(ApiError::conflict("That username is taken."));
    }
    let role = link.role.as_deref().and_then(Role::parse).unwrap_or(Role::Member);
    let password = body.password.clone();
    let hash = blocking(move || hash_password(&password)).await?;
    let user = match insert_user(&mut tx, &body.username, &hash, role.as_str()).await {
        Ok(user) => user,
        Err(sqlx::Error::Database(e)) if e.is_unique_violation() => {
            return Err(ApiError::conflict("That username is taken."));
        }
        Err(e) => return Err(e.into()),
    };
    set_used_by(&mut tx, link.id, user.id).await?;
    signed_in(&state, tx, &user, StatusCode::CREATED).await
}

#[derive(Deserialize)]
struct ResetPasswordIn {
    password: String,
}

async fn reset_password(
    State(state): State<AppState>,
    Path(token): Path<String>,
    Body(body): Body<ResetPasswordIn>,
) -> ApiResult<Response> {
    if let Some(problem) = password_problem(&body.password) {
        return Err(unprocessable(problem));
    }
    let mut tx = state.pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let gone = || ApiError::new(StatusCode::GONE, LINK_GONE);
    let link = consume_link(&mut tx, &token, "password_reset").await?.ok_or_else(gone)?;
    let user_id = link.user_id.ok_or_else(gone)?;
    let mut user = User::by_id(&mut *tx, user_id).await?.filter(|u| u.is_active).ok_or_else(gone)?;
    let password = body.password.clone();
    let hash = blocking(move || hash_password(&password)).await?;
    sqlx::query("UPDATE app_user SET password_hash = $2 WHERE id = $1")
        .bind(user.id)
        .bind(&hash)
        .execute(&mut *tx)
        .await?;
    user.password_hash = hash;
    set_used_by(&mut tx, link.id, user.id).await?;
    revoke_member_credentials(&mut tx, &mut user, None).await?;
    if user.two_factor_enabled() {
        // A reset link sets the password; it never stands in for the second factor.
        let challenge = create_challenge(&mut tx, user.id).await?;
        tx.commit().await?;
        return Ok(challenge_response(challenge));
    }
    signed_in(&state, tx, &user, StatusCode::OK).await
}
