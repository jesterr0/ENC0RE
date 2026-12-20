//! Personal API tokens: members manage their own, admins see and revoke
//! members' (the Python core's `enc0re.web.routes.tokens`). These are browser
//! routes; the tokens themselves work only on the read API under /api/v1.

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{json, Map};

use crate::activity::{self, Target};
use crate::auth::tokens::{create_token, list_tokens, revoke_token, ApiToken, MAX_PER_MEMBER};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::User;
use crate::web::extract::{Body, FullPath, PathParams};
use crate::web::session::{lock_live_session, Admin, CurrentUser};
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/account/tokens", get(my_tokens).post(new_token))
        .route("/account/tokens/{token_id}", delete(delete_my_token))
        .route("/members/{user_id}/tokens", get(member_tokens))
        .route("/members/{user_id}/tokens/{token_id}", delete(delete_member_token))
}

#[derive(Deserialize)]
struct TokenIn {
    name: String,
    #[serde(default = "read_scope")]
    scope: String,
}

fn read_scope() -> String {
    "read".to_owned()
}

/// Returned once, at creation: `token` is the only copy.
#[derive(Serialize)]
struct TokenCreatedOut {
    #[serde(flatten)]
    row: ApiToken,
    token: String,
}

async fn my_tokens(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
) -> ApiResult<Json<Vec<ApiToken>>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(list_tokens(&mut db, authed.user.id).await?))
}

async fn new_token(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    FullPath(path): FullPath,
    Body(body): Body<TokenIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    let length = body.name.chars().count();
    if length < 1 {
        errors.push(&["body", "name"], "string_too_short", "String should have at least 1 character");
    } else if length > 64 {
        errors.push(&["body", "name"], "string_too_long", "String should have at most 64 characters");
    }
    if body.scope != "read" && body.scope != "write" {
        errors.push(&["body", "scope"], "literal_error", "Input should be 'read' or 'write'");
    }
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    let name = body.name.trim();
    if name.is_empty() {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, "Give the token a name."));
    }
    let Some((token, row)) = create_token(&mut tx, authed.user.id, name, &body.scope).await? else {
        return Err(ApiError::conflict(format!(
            "You can have up to {MAX_PER_MEMBER} tokens. Revoke one first."
        )));
    };
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(TokenCreatedOut { row, token })).into_response())
}

async fn delete_my_token(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(token_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut db = state.pool.acquire().await?;
    match revoke_token(&mut db, authed.user.id, token_id).await? {
        Some(_) => Ok(StatusCode::NO_CONTENT),
        None => Err(ApiError::new(StatusCode::NOT_FOUND, "No such token.")),
    }
}

/// A member's tokens, names and dates only.
async fn member_tokens(
    State(state): State<AppState>,
    Admin(_): Admin,
    PathParams(user_id): PathParams<i64>,
) -> ApiResult<Json<Vec<ApiToken>>> {
    let mut db = state.pool.acquire().await?;
    if User::by_id(&mut *db, user_id).await?.is_none() {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Member not found."));
    }
    Ok(Json(list_tokens(&mut db, user_id).await?))
}

async fn delete_member_token(
    State(state): State<AppState>,
    Admin(mut authed): Admin,
    FullPath(path): FullPath,
    PathParams((user_id, token_id)): PathParams<(i64, i64)>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_live_session(&mut tx, &mut authed, &path).await?;
    if !authed.user.is_admin() {
        return Err(ApiError::forbidden("Admin permission required."));
    }
    let Some(name) = revoke_token(&mut tx, user_id, token_id).await? else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such token."));
    };
    if let Some(user) = User::by_id(&mut *tx, user_id).await? {
        let mut details = Map::new();
        details.insert("token".into(), json!(name));
        activity::record(&mut tx, Some(&authed.user), "member.token_revoked", Target::member(&user), details)
            .await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
