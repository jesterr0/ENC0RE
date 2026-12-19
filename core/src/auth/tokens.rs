//! Personal API tokens: bearer tokens for /api/v1, read-only unless made with
//! write scope (the Python core's `enc0re.auth.tokens`).
//!
//! A token is `pt_` plus 32 random bytes (base64url), shown once. The database
//! stores only its SHA-256. Revoking deletes the row; so does deactivating the owner.

use chrono::{DateTime, Duration, Utc};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use super::{sha256_hex, token_urlsafe};
use crate::models::User;

pub const PREFIX: &str = "pt_";
pub const MAX_PER_MEMBER: i64 = 5;
/// last_used_at is written at most this often per token.
pub const TOUCH_INTERVAL: Duration = Duration::minutes(1);

#[derive(Clone, Debug, FromRow, Serialize)]
pub struct ApiToken {
    pub id: i64,
    #[serde(skip)]
    pub user_id: i64,
    pub name: String,
    pub scope: String,
    pub created_at: DateTime<Utc>,
    pub last_used_at: Option<DateTime<Utc>>,
}

const COLUMNS: &str = "id, user_id, name, scope, created_at, last_used_at";

/// Create a named token. None when the member already has MAX_PER_MEMBER.
pub async fn create_token(
    db: &mut PgConnection,
    user_id: i64,
    name: &str,
    scope: &str,
) -> sqlx::Result<Option<(String, ApiToken)>> {
    // Lock the member's row so two concurrent creates can't both pass the count.
    sqlx::query("SELECT id FROM app_user WHERE id = $1 FOR UPDATE")
        .bind(user_id)
        .execute(&mut *db)
        .await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM api_token WHERE user_id = $1")
        .bind(user_id)
        .fetch_one(&mut *db)
        .await?;
    if count >= MAX_PER_MEMBER {
        return Ok(None);
    }
    let token = format!("{PREFIX}{}", token_urlsafe(32));
    let row = sqlx::query_as(&format!(
        "INSERT INTO api_token (user_id, name, token_hash, scope) VALUES ($1, $2, $3, $4) \
         RETURNING {COLUMNS}"
    ))
    .bind(user_id)
    .bind(name)
    .bind(sha256_hex(&token))
    .bind(scope)
    .fetch_one(&mut *db)
    .await?;
    Ok(Some((token, row)))
}

/// The live token for a bearer value and its owner, or None. Records when it was last used.
pub async fn find_token(
    db: &mut PgConnection,
    token: &str,
) -> sqlx::Result<Option<(ApiToken, User)>> {
    if !token.starts_with(PREFIX) {
        return Ok(None);
    }
    let row: Option<ApiToken> =
        sqlx::query_as(&format!("SELECT {COLUMNS} FROM api_token WHERE token_hash = $1"))
            .bind(sha256_hex(token))
            .fetch_optional(&mut *db)
            .await?;
    let Some(mut row) = row else {
        return Ok(None);
    };
    let Some(mut user) = User::by_id(&mut *db, row.user_id).await?.filter(|u| u.is_active) else {
        return Ok(None);
    };
    let now = Utc::now();
    if row.last_used_at.is_none_or(|last| now - last > TOUCH_INTERVAL) {
        sqlx::query("UPDATE api_token SET last_used_at = $2 WHERE id = $1")
            .bind(row.id)
            .bind(now)
            .execute(&mut *db)
            .await?;
        sqlx::query("UPDATE app_user SET last_seen_at = $2 WHERE id = $1")
            .bind(user.id)
            .bind(now)
            .execute(&mut *db)
            .await?;
        row.last_used_at = Some(now);
        user.last_seen_at = Some(now);
    }
    Ok(Some((row, user)))
}

pub async fn list_tokens(db: &mut PgConnection, user_id: i64) -> sqlx::Result<Vec<ApiToken>> {
    sqlx::query_as(&format!(
        "SELECT {COLUMNS} FROM api_token WHERE user_id = $1 ORDER BY created_at, id"
    ))
    .bind(user_id)
    .fetch_all(db)
    .await
}

/// Delete one of `user_id`'s tokens, returning its name; None when it has no such token.
pub async fn revoke_token(
    db: &mut PgConnection,
    user_id: i64,
    token_id: i64,
) -> sqlx::Result<Option<String>> {
    sqlx::query_scalar("DELETE FROM api_token WHERE id = $1 AND user_id = $2 RETURNING name")
        .bind(token_id)
        .bind(user_id)
        .fetch_optional(db)
        .await
}
