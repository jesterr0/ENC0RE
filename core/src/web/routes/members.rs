//! Manager-only membership: members, invites, password-reset links, and
//! avatars (the Python core's `enc0re.web.routes.members` and `enc0re.avatars`).

use std::collections::BTreeMap;

use axum::body::Body as RawBody;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post, put};
use axum::{Json, Router};
use chrono::Utc;
use http_body_util::BodyExt;
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::{Acquire, FromRow, PgConnection};

use crate::activity::{self, Target};
use crate::auth::access::{has_other_active_admin, lock_member_access, set_member_access};
use crate::auth::links::{INVITE_MAX_DAYS, RESET_MAX_HOURS, issue_invite, issue_password_reset};
use crate::branding::{media_dir, sniff_raster, store_file};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::labels::{Assignment, assignments};
use crate::models::{Role, User, valid_email, valid_username};
use crate::settings;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{Body, FullPath, PathParams};
use crate::web::routes::me::avatar_url;
use crate::web::session::{Admin, CurrentUser, Manager, lock_live_session};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/members", get(list_members))
        .route("/members/{user_id}", patch(update_member))
        .route("/members/{user_id}/avatar", delete(delete_member_avatar))
        .route("/members/{user_id}/password-reset", post(create_password_reset))
        .route("/members/{user_id}/reset-request", delete(dismiss_reset_request))
        .route("/avatars", get(member_avatars))
        .route("/account/avatar", put(upload_avatar).delete(delete_avatar))
        .route("/invites", get(list_invites).post(create_invite))
        .route("/invites/{invite_id}/revoke", post(revoke_invite))
}

const MAX_AVATAR_BYTES: usize = 2 * 1024 * 1024;
const AVATAR_KINDS: &[&str] = &["png", "jpg", "webp", "gif"];

// ---------------------------------------------------------------- members

#[derive(Serialize)]
struct MemberOut {
    id: i64,
    username: String,
    /// Admins only.
    #[serde(skip_serializing_if = "Option::is_none")]
    email: Option<Option<String>>,
    role: &'static str,
    is_active: bool,
    created_at: Ts,
    last_login_at: Option<Ts>,
    last_seen_at: Option<Ts>,
    active_claims: i64,
    avatar_url: Option<String>,
    /// Personal API tokens; 0 for managers.
    api_tokens: i64,
    /// Member labels in display order (docs/scope/member-labels.md).
    labels: Vec<Assignment>,
    two_factor_enabled: bool,
    two_factor_required: bool,
    /// Admins only: when the member asked for a password reset from the sign-in page.
    #[serde(skip_serializing_if = "Option::is_none")]
    reset_requested_at: Option<Option<Ts>>,
}

#[derive(FromRow)]
struct MemberRow {
    #[sqlx(flatten)]
    user: User,
    active_claims: i64,
    api_tokens: i64,
}

async fn members(db: &mut PgConnection, viewer: &User, only: Option<i64>) -> ApiResult<Vec<MemberOut>> {
    let rows: Vec<MemberRow> = sqlx::query_as(&format!(
        "SELECT {}, \
         (SELECT count(*) FROM claim c WHERE c.member_id = u.id AND c.state = 'active') AS active_claims, \
         (SELECT count(*) FROM api_token t WHERE t.user_id = u.id) AS api_tokens \
         FROM app_user u WHERE $1::bigint IS NULL OR u.id = $1 ORDER BY lower(u.username)",
        crate::models::USER_COLUMNS.split(", ").map(|c| format!("u.{c}")).collect::<Vec<_>>().join(", ")
    ))
    .bind(only)
    .fetch_all(&mut *db)
    .await?;
    let mut labels = assignments(db, only).await?;
    let level = settings::get_str(&mut *db, "auth.require_two_factor").await?;
    let admin = viewer.is_admin();
    Ok(rows
        .into_iter()
        .map(|MemberRow { user: u, active_claims, api_tokens }| MemberOut {
            id: u.id,
            email: admin.then(|| u.email.clone()),
            role: u.role.as_str(),
            is_active: u.is_active,
            created_at: u.created_at,
            last_login_at: u.last_login_at,
            last_seen_at: u.last_seen_at,
            active_claims,
            avatar_url: avatar_url(&u),
            api_tokens: if admin { api_tokens } else { 0 },
            labels: labels.remove(&u.id).unwrap_or_default(),
            two_factor_enabled: u.two_factor_enabled(),
            two_factor_required: level == "everyone" || (level == "managers" && u.is_staff()),
            reset_requested_at: admin.then_some(u.reset_requested_at),
            username: u.username,
        })
        .collect())
}

async fn one_member(db: &mut PgConnection, viewer: &User, user_id: i64) -> ApiResult<MemberOut> {
    members(db, viewer, Some(user_id)).await?.pop().ok_or_else(ApiError::not_found)
}

async fn list_members(State(state): State<AppState>, Manager(authed): Manager) -> ApiResult<Json<Vec<MemberOut>>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(members(&mut db, &authed.user, None).await?))
}

/// Tells a field sent as null (`Some(None)`) from one left out (`None`).
fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(d: D) -> Result<Option<Option<T>>, D::Error> {
    Option::<T>::deserialize(d).map(Some)
}

#[derive(Deserialize)]
struct MemberPatch {
    #[serde(default)]
    username: Option<String>,
    #[serde(default, deserialize_with = "present")]
    email: Option<Option<String>>,
    #[serde(default)]
    role: Option<String>,
    #[serde(default)]
    is_active: Option<bool>,
}

fn require_admin(user: &User) -> ApiResult<()> {
    if user.is_admin() { Ok(()) } else { Err(ApiError::forbidden("Admin permission required.")) }
}

fn require_manager(user: &User) -> ApiResult<()> {
    if user.is_staff() { Ok(()) } else { Err(ApiError::forbidden("Staff permission required.")) }
}

async fn find_member(db: &mut PgConnection, user_id: i64) -> ApiResult<User> {
    User::by_id(&mut *db, user_id).await?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Member not found."))
}

fn check_patch(body: &MemberPatch) -> ApiResult<Option<Role>> {
    let mut errors = ValidationErrors::default();
    if let Some(name) = &body.username
        && !valid_username(name)
    {
        errors.push(
            &["body", "username"],
            "string_pattern_mismatch",
            "String should match pattern '^[A-Za-z0-9_.-]{2,64}$'",
        );
    }
    if let Some(Some(email)) = &body.email {
        if email.chars().count() > 254 {
            errors.push(&["body", "email"], "string_too_long", "String should have at most 254 characters");
        } else if !valid_email(email) {
            errors.push(
                &["body", "email"],
                "string_pattern_mismatch",
                "String should match pattern '^[^\\s@\\x00]+@[^\\s@\\x00]+\\.[^\\s@\\x00]+$'",
            );
        }
    }
    let role = body.role.as_deref().map(Role::parse);
    if role == Some(None) {
        errors.push(&["body", "role"], "literal_error", "Input should be 'admin', 'manager' or 'member'");
    }
    errors.finish()?;
    Ok(role.flatten())
}

async fn update_member(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(user_id): PathParams<i64>,
    FullPath(path): FullPath,
    Body(body): Body<MemberPatch>,
) -> ApiResult<Json<MemberOut>> {
    let new_role = check_patch(&body)?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_manager(&authed.user)?;
    let mut user = find_member(&mut tx, user_id).await?;
    if new_role.is_some() || user.is_staff() || body.username.is_some() || body.email.is_some() {
        require_admin(&authed.user)?;
    }
    let role = new_role.unwrap_or(user.role);
    let active = body.is_active.unwrap_or(user.is_active);
    if user.is_admin()
        && user.is_active
        && (role != Role::Admin || !active)
        && !has_other_active_admin(&mut tx, &user).await?
    {
        return Err(ApiError::conflict("The group must keep at least one active Admin."));
    }
    let actor = Some(&authed.user);
    let target = Target::member(&user);
    if let Some(name) = body.username.as_ref().filter(|n| **n != user.username) {
        let mut savepoint = (&mut *tx).begin().await?;
        let renamed = sqlx::query("UPDATE app_user SET username = $2 WHERE id = $1")
            .bind(user.id)
            .bind(name)
            .execute(&mut *savepoint)
            .await;
        match renamed {
            Ok(_) => savepoint.commit().await?,
            Err(sqlx::Error::Database(e)) if e.is_unique_violation() => {
                savepoint.rollback().await?;
                return Err(ApiError::conflict("That username is taken."));
            }
            Err(e) => return Err(e.into()),
        }
        let previous = std::mem::replace(&mut user.username, name.clone());
        let details = Map::from_iter([("changes".to_owned(), json!({"username": [previous, name]}))]);
        activity::record(&mut tx, actor, "member.username_changed", target.clone(), details).await?;
    }
    if let Some(email) = body.email.as_ref().filter(|e| **e != user.email) {
        sqlx::query("UPDATE app_user SET email = $2 WHERE id = $1").bind(user.id).bind(email).execute(&mut *tx).await?;
        user.email = email.clone();
        activity::record_plain(&mut tx, actor, "member.email_changed", target.clone()).await?;
    }
    if role != user.role {
        let details =
            Map::from_iter([("changes".to_owned(), json!({"role": [user.role.as_str(), role.as_str()]}))]);
        activity::record(&mut tx, actor, "member.role_changed", target.clone(), details).await?;
    }
    if active != user.is_active {
        let action = if active { "member.reactivated" } else { "member.deactivated" };
        activity::record_plain(&mut tx, actor, action, target).await?;
    }
    if new_role.is_some() || body.is_active.is_some() {
        set_member_access(&mut tx, &mut user, role, active).await?;
    }
    let out = one_member(&mut tx, &authed.user, user.id).await?;
    tx.commit().await?;
    Ok(Json(out))
}

// ---------------------------------------------------------------- avatars

/// Change the reference and return the old file to check once committed.
async fn replace_avatar(db: &mut PgConnection, user: &mut User, name: Option<String>) -> sqlx::Result<Option<String>> {
    sqlx::query("UPDATE app_user SET avatar = $2 WHERE id = $1").bind(user.id).bind(&name).execute(db).await?;
    let previous = std::mem::replace(&mut user.avatar, name.clone());
    Ok(previous.filter(|p| Some(p) != name.as_ref()))
}

/// Delete an avatar file no member uses any more, under the lock uploads take.
async fn reclaim_avatar(state: &AppState, name: Option<String>) -> ApiResult<()> {
    let Some(name) = name else { return Ok(()) };
    let mut tx = state.pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let in_use: Option<i64> =
        sqlx::query_scalar("SELECT id FROM app_user WHERE avatar = $1 LIMIT 1").bind(&name).fetch_optional(&mut *tx).await?;
    if in_use.is_none()
        && let Err(e) = std::fs::remove_file(state.config.media_dir.join(&name))
        && e.kind() != std::io::ErrorKind::NotFound
    {
        tracing::error!("Could not reclaim unused avatar {name}: {e}");
    }
    tx.commit().await?;
    Ok(())
}

async fn delete_member_avatar(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(user_id): PathParams<i64>,
    FullPath(path): FullPath,
) -> ApiResult<Json<MemberOut>> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_manager(&authed.user)?;
    let mut user = find_member(&mut tx, user_id).await?;
    if user.is_staff() {
        require_admin(&authed.user)?;
    }
    let previous = replace_avatar(&mut tx, &mut user, None).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "member.avatar_removed", Target::member(&user)).await?;
    let out = one_member(&mut tx, &authed.user, user.id).await?;
    tx.commit().await?;
    reclaim_avatar(&state, previous).await?;
    Ok(Json(out))
}

#[derive(Serialize)]
struct AvatarOut {
    avatar_url: Option<String>,
}

/// Username → avatar URL for every member who has one. Any signed-in member;
/// groups are small, so the client fetches this once.
async fn member_avatars(State(state): State<AppState>, CurrentUser(_): CurrentUser) -> ApiResult<Json<BTreeMap<String, String>>> {
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT username, avatar FROM app_user WHERE avatar IS NOT NULL").fetch_all(&state.pool).await?;
    Ok(Json(rows.into_iter().map(|(name, avatar)| (name, format!("/media/{avatar}"))).collect()))
}

fn too_large() -> ApiError {
    ApiError::new(
        StatusCode::PAYLOAD_TOO_LARGE,
        format!("An avatar must be at most {} MB.", MAX_AVATAR_BYTES / 1024 / 1024),
    )
}

/// Read the raw body, stopping as soon as it exceeds the size limit.
async fn avatar_body(body: RawBody) -> ApiResult<Vec<u8>> {
    let mut body = body;
    let mut data = Vec::new();
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| ApiError::new(StatusCode::BAD_REQUEST, "There was an error parsing the body"))?;
        if let Ok(chunk) = frame.into_data() {
            if data.len() + chunk.len() > MAX_AVATAR_BYTES {
                return Err(too_large());
            }
            data.extend_from_slice(&chunk);
        }
    }
    Ok(data)
}

/// Body: the image bytes. The type is detected from the bytes, not the headers.
async fn upload_avatar(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    FullPath(path): FullPath,
    body: RawBody,
) -> ApiResult<Json<AvatarOut>> {
    let data = avatar_body(body).await?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    let rejected = |m: &str| ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, m);
    if data.is_empty() {
        return Err(rejected("The upload is empty."));
    }
    let Some(ext) = sniff_raster(&data).filter(|e| AVATAR_KINDS.contains(e)) else {
        return Err(rejected("Use a PNG, JPEG, WebP, or GIF image."));
    };
    let name = format!("avatar-{}.{ext}", &hex::encode(Sha256::digest(&data))[..16]);
    let dir = media_dir(&state.config.media_dir).map_err(|e| io_error(e))?;
    store_file(&dir, &name, &data).map_err(|e| io_error(e))?;
    let previous = replace_avatar(&mut tx, &mut authed.user, Some(name)).await?;
    tx.commit().await?;
    reclaim_avatar(&state, previous).await?;
    Ok(Json(AvatarOut { avatar_url: avatar_url(&authed.user) }))
}

async fn delete_avatar(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    FullPath(path): FullPath,
) -> ApiResult<Json<AvatarOut>> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    let previous = replace_avatar(&mut tx, &mut authed.user, None).await?;
    tx.commit().await?;
    reclaim_avatar(&state, previous).await?;
    Ok(Json(AvatarOut { avatar_url: None }))
}

fn io_error(e: std::io::Error) -> ApiError {
    tracing::error!("avatar: {e}");
    ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error")
}

// ---------------------------------------------------------------- reset links

/// Returned once, at creation. The path holds the only copy of the token.
#[derive(Serialize)]
struct IssuedLinkOut {
    id: i64,
    path: String,
    expires_at: Ts,
}

#[derive(Deserialize)]
struct ResetIn {
    #[serde(default = "default_hours")]
    hours: i64,
}

fn default_hours() -> i64 {
    24
}

fn int_range(field: &str, value: i64, min: i64, max: i64) -> ApiResult<()> {
    let mut errors = ValidationErrors::default();
    if value < min {
        errors.push(&["body", field], "greater_than_equal", format!("Input should be greater than or equal to {min}"));
    } else if value > max {
        errors.push(&["body", field], "less_than_equal", format!("Input should be less than or equal to {max}"));
    }
    errors.finish()
}

async fn create_password_reset(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    PathParams(user_id): PathParams<i64>,
    FullPath(path): FullPath,
    Body(body): Body<ResetIn>,
) -> ApiResult<Response> {
    int_range("hours", body.hours, 1, RESET_MAX_HOURS as i64)?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_admin(&authed.user)?;
    let user = find_member(&mut tx, user_id).await?;
    if !user.is_active {
        return Err(ApiError::conflict("Reactivate the member first."));
    }
    let issued = issue_password_reset(&mut tx, user.id, body.hours as i32, authed.user.id).await?;
    let details = Map::from_iter([("hours".to_owned(), json!(body.hours))]);
    activity::record(&mut tx, Some(&authed.user), "member.reset_link", Target::member(&user), details).await?;
    tx.commit().await?;
    let out = IssuedLinkOut {
        id: issued.link.id,
        path: format!("/reset/{}", issued.token),
        expires_at: issued.link.expires_at,
    };
    Ok((StatusCode::CREATED, Json(out)).into_response())
}

/// Close a member's reset request without issuing a link (it wasn't them).
async fn dismiss_reset_request(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    PathParams(user_id): PathParams<i64>,
    FullPath(path): FullPath,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_admin(&authed.user)?;
    let user = find_member(&mut tx, user_id).await?;
    if user.reset_requested_at.is_some() {
        sqlx::query("UPDATE app_user SET reset_requested_at = NULL WHERE id = $1").bind(user.id).execute(&mut *tx).await?;
        activity::record_plain(&mut tx, Some(&authed.user), "member.reset_request_dismissed", Target::member(&user))
            .await?;
        tx.commit().await?;
    }
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- invites

#[derive(Serialize)]
struct InviteOut {
    id: i64,
    role: Option<String>,
    note: Option<String>,
    status: &'static str,
    created_at: Ts,
    expires_at: Ts,
    created_by: Option<String>,
    used_by: Option<String>,
}

#[derive(FromRow)]
struct InviteRow {
    #[sqlx(flatten)]
    link: crate::auth::links::AccessLink,
    created_by: Option<String>,
    used_by: Option<String>,
}

async fn list_invites(State(state): State<AppState>, Manager(authed): Manager) -> ApiResult<Json<Vec<InviteOut>>> {
    let rows: Vec<InviteRow> = sqlx::query_as(
        "SELECT l.id, l.kind, l.role, l.user_id, l.note, l.created_by_id, l.created_at, l.expires_at, l.used_at, \
         l.used_by_id, l.revoked_at, c.username AS created_by, r.username AS used_by \
         FROM access_link l LEFT JOIN app_user c ON c.id = l.created_by_id \
         LEFT JOIN app_user r ON r.id = l.used_by_id \
         WHERE l.kind = 'invite' AND ($1 OR l.role = 'member') ORDER BY l.created_at DESC LIMIT 200",
    )
    .bind(authed.user.is_admin())
    .fetch_all(&state.pool)
    .await?;
    let now = Utc::now();
    Ok(Json(
        rows.into_iter()
            .map(|InviteRow { link, created_by, used_by }| InviteOut {
                id: link.id,
                status: link.status(now),
                role: link.role,
                note: link.note,
                created_at: link.created_at,
                expires_at: link.expires_at,
                created_by,
                used_by,
            })
            .collect(),
    ))
}

#[derive(Deserialize)]
struct InviteIn {
    #[serde(default = "member_role")]
    role: Value,
    #[serde(default = "default_days")]
    days: i64,
    #[serde(default)]
    note: Option<String>,
}

fn member_role() -> Value {
    json!("member")
}

fn default_days() -> i64 {
    7
}

async fn create_invite(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    FullPath(path): FullPath,
    Body(body): Body<InviteIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    let role = match body.role.as_str() {
        Some(r @ ("manager" | "member")) => r.to_owned(),
        _ => {
            errors.push(&["body", "role"], "literal_error", "Input should be 'manager' or 'member'");
            String::new()
        }
    };
    if body.days < 1 {
        errors.push(&["body", "days"], "greater_than_equal", "Input should be greater than or equal to 1");
    } else if body.days > INVITE_MAX_DAYS as i64 {
        errors.push(
            &["body", "days"],
            "less_than_equal",
            format!("Input should be less than or equal to {INVITE_MAX_DAYS}"),
        );
    }
    if body.note.as_ref().is_some_and(|n| n.chars().count() > 200) {
        errors.push(&["body", "note"], "string_too_long", "String should have at most 200 characters");
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_manager(&authed.user)?;
    if role == "manager" {
        require_admin(&authed.user)?;
    }
    let note = body.note.as_deref().map(str::trim).filter(|n| !n.is_empty());
    let issued = issue_invite(&mut tx, &role, body.days as i32, authed.user.id, note).await?;
    let label = note.map(str::to_owned).unwrap_or_else(|| format!("#{}", issued.link.id));
    let details = Map::from_iter([("role".to_owned(), json!(role)), ("days".to_owned(), json!(body.days))]);
    activity::record(&mut tx, Some(&authed.user), "member.invited", Target::new("invite", Some(issued.link.id), label), details)
        .await?;
    tx.commit().await?;
    let out = IssuedLinkOut {
        id: issued.link.id,
        path: format!("/join/{}", issued.token),
        expires_at: issued.link.expires_at,
    };
    Ok((StatusCode::CREATED, Json(out)).into_response())
}

async fn revoke_invite(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(invite_id): PathParams<i64>,
    FullPath(path): FullPath,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    require_manager(&authed.user)?;
    let link: Option<(Option<String>, Option<String>, bool)> = sqlx::query_as(
        "SELECT role, note, used_at IS NULL AND revoked_at IS NULL FROM access_link WHERE id = $1 AND kind = 'invite'",
    )
    .bind(invite_id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some((role, note, open)) = link else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Invite not found."));
    };
    if role.as_deref() == Some("manager") {
        require_admin(&authed.user)?;
    }
    if open {
        sqlx::query("UPDATE access_link SET revoked_at = now() WHERE id = $1").bind(invite_id).execute(&mut *tx).await?;
        let label = note.unwrap_or_else(|| format!("#{invite_id}"));
        activity::record_plain(&mut tx, Some(&authed.user), "member.invite_revoked", Target::new("invite", Some(invite_id), label))
            .await?;
        tx.commit().await?;
    }
    Ok(StatusCode::NO_CONTENT)
}
