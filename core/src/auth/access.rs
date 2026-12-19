//! Serialize account changes and the redemption of credentials they can revoke
//! (the Python core's `enc0re.auth.access`).

use sqlx::PgConnection;

use super::sessions::{end_all_sessions, end_other_sessions};
use crate::models::{Role, User};

pub const MEMBER_ACCESS_LOCK: i64 = 7_340_002;

pub async fn lock_member_access(db: &mut PgConnection) -> sqlx::Result<()> {
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(MEMBER_ACCESS_LOCK).execute(db).await?;
    Ok(())
}

pub async fn has_other_active_admin(db: &mut PgConnection, user: &User) -> sqlx::Result<bool> {
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM app_user \
         WHERE role = 'admin' AND is_active AND id <> $1)",
    )
    .bind(user.id)
    .fetch_one(db)
    .await
}

/// Apply an authorized change while holding the member access lock.
pub async fn set_member_access(
    db: &mut PgConnection,
    user: &mut User,
    role: Role,
    active: bool,
) -> sqlx::Result<()> {
    if user.is_admin() && (role != Role::Admin || !active) {
        sqlx::query(&revoke_links_sql(
            "created_by_id = $1 AND (kind = 'password_reset' OR role = 'manager')",
        ))
        .bind(user.id)
        .execute(&mut *db)
        .await?;
    }
    if user.role != role || !active {
        end_member_logins(db, user, None).await?;
    }
    if !active {
        revoke_all_tokens(db, user.id).await?;
    }
    sqlx::query("UPDATE app_user SET role = $2, is_active = $3 WHERE id = $1")
        .bind(user.id)
        .bind(role.as_str())
        .bind(active)
        .execute(&mut *db)
        .await?;
    user.role = role;
    user.is_active = active;
    Ok(())
}

pub async fn end_member_logins(
    db: &mut PgConnection,
    user: &mut User,
    keep_session_id: Option<i64>,
) -> sqlx::Result<()> {
    match keep_session_id {
        None => end_all_sessions(db, user.id).await?,
        Some(keep) => end_other_sessions(db, user.id, keep).await?,
    }
    sqlx::query(
        "UPDATE app_user SET totp_pending_secret = NULL, reset_requested_at = NULL WHERE id = $1",
    )
    .bind(user.id)
    .execute(&mut *db)
    .await?;
    user.totp_pending_secret = None;
    user.reset_requested_at = None;
    sqlx::query("DELETE FROM login_challenge WHERE user_id = $1")
        .bind(user.id)
        .execute(&mut *db)
        .await?;
    sqlx::query(&revoke_links_sql("user_id = $1 AND kind = 'password_reset'"))
        .bind(user.id)
        .execute(&mut *db)
        .await?;
    Ok(())
}

/// Invalidate everything issued before a credential recovery or factor change.
pub async fn revoke_member_credentials(
    db: &mut PgConnection,
    user: &mut User,
    keep_session_id: Option<i64>,
) -> sqlx::Result<()> {
    end_member_logins(db, user, keep_session_id).await?;
    revoke_all_tokens(db, user.id).await
}

pub async fn revoke_all_tokens(db: &mut PgConnection, user_id: i64) -> sqlx::Result<()> {
    sqlx::query("DELETE FROM api_token WHERE user_id = $1").bind(user_id).execute(db).await?;
    Ok(())
}

/// Revoke the still-usable access links matching `criteria` (which binds `$1`).
fn revoke_links_sql(criteria: &str) -> String {
    format!(
        "UPDATE access_link SET revoked_at = now() \
         WHERE {criteria} AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now()"
    )
}
