//! Server-side login sessions (the Python core's `enc0re.auth.sessions`).
//!
//! The cookie carries a random token; the database stores only its SHA-256,
//! so a leaked dump can't be replayed as cookies. Each session also has a CSRF
//! token that the frontend sends back in the X-CSRF-Token header.

use chrono::{DateTime, Duration, Utc};
use sqlx::{FromRow, PgConnection};

use super::{sha256_hex, token_urlsafe};
use crate::models::User;

/// A session's expiry and last-seen time are written at most this often.
pub const TOUCH_INTERVAL: Duration = Duration::minutes(5);

#[derive(Clone, Debug, FromRow)]
pub struct UserSession {
    pub id: i64,
    pub token_hash: String,
    pub csrf_token: String,
    pub user_id: i64,
    pub expires_at: DateTime<Utc>,
    pub last_seen_at: DateTime<Utc>,
}

/// Start a session for `user`. Returns the cookie token and the session.
pub async fn create_session(
    db: &mut PgConnection,
    user: &User,
    days: i64,
) -> sqlx::Result<(String, UserSession)> {
    let token = token_urlsafe(32);
    let session: UserSession = sqlx::query_as(
        "INSERT INTO user_session (token_hash, csrf_token, user_id, expires_at, last_seen_at) \
         VALUES ($1, $2, $3, now() + make_interval(days => $4), now()) \
         RETURNING id, token_hash, csrf_token, user_id, expires_at, last_seen_at",
    )
    .bind(sha256_hex(&token))
    .bind(token_urlsafe(32))
    .bind(user.id)
    .bind(days as i32)
    .fetch_one(&mut *db)
    .await?;
    // Signed in: they have their password, so an open reset request is moot.
    sqlx::query(
        "UPDATE app_user SET last_login_at = now(), last_seen_at = now(), \
         reset_requested_at = NULL WHERE id = $1",
    )
    .bind(user.id)
    .execute(&mut *db)
    .await?;
    Ok((token, session))
}

/// The live session for a cookie token, with its member, extending it while in use.
pub async fn find_session(
    db: &mut PgConnection,
    token: Option<&str>,
    session_days: i64,
) -> sqlx::Result<Option<(UserSession, User)>> {
    let Some(token) = token.filter(|t| !t.is_empty()) else {
        return Ok(None);
    };
    let session: Option<UserSession> = sqlx::query_as(
        "SELECT id, token_hash, csrf_token, user_id, expires_at, last_seen_at \
         FROM user_session WHERE token_hash = $1",
    )
    .bind(sha256_hex(token))
    .fetch_optional(&mut *db)
    .await?;
    let Some(mut session) = session else {
        return Ok(None);
    };
    let user = User::by_id(&mut *db, session.user_id).await?;
    let now = Utc::now();
    let Some(user) = user.filter(|u| u.is_active && session.expires_at > now) else {
        end_session(db, session.id).await?;
        return Ok(None);
    };
    if now - session.last_seen_at > TOUCH_INTERVAL {
        // Renewal keeps the idle window and caps inflated legacy sessions.
        let lifetime =
            (session.expires_at - session.last_seen_at).min(Duration::days(session_days));
        session.last_seen_at = now;
        session.expires_at = now + lifetime;
        sqlx::query("UPDATE user_session SET last_seen_at = $2, expires_at = $3 WHERE id = $1")
            .bind(session.id)
            .bind(session.last_seen_at)
            .bind(session.expires_at)
            .execute(&mut *db)
            .await?;
        sqlx::query("UPDATE app_user SET last_seen_at = $2 WHERE id = $1")
            .bind(user.id)
            .bind(now)
            .execute(&mut *db)
            .await?;
    }
    Ok(Some((session, user)))
}

/// Replace a session's cookie without changing its CSRF token or expiry.
pub async fn rotate_session_token(db: &mut PgConnection, session_id: i64) -> sqlx::Result<String> {
    let token = token_urlsafe(32);
    sqlx::query("UPDATE user_session SET token_hash = $2 WHERE id = $1")
        .bind(session_id)
        .bind(sha256_hex(&token))
        .execute(db)
        .await?;
    Ok(token)
}

pub async fn end_session(db: &mut PgConnection, session_id: i64) -> sqlx::Result<()> {
    sqlx::query("DELETE FROM user_session WHERE id = $1").bind(session_id).execute(db).await?;
    Ok(())
}

pub async fn end_all_sessions(db: &mut PgConnection, user_id: i64) -> sqlx::Result<()> {
    sqlx::query("DELETE FROM user_session WHERE user_id = $1").bind(user_id).execute(db).await?;
    Ok(())
}

/// Sign the member out everywhere except the session `keep_id`.
pub async fn end_other_sessions(
    db: &mut PgConnection,
    user_id: i64,
    keep_id: i64,
) -> sqlx::Result<()> {
    sqlx::query("DELETE FROM user_session WHERE user_id = $1 AND id <> $2")
        .bind(user_id)
        .bind(keep_id)
        .execute(db)
        .await?;
    Ok(())
}
