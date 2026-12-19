//! Invites and password-reset links: manager-issued, one-time
//! (the Python core's `enc0re.auth.links`).

use chrono::{DateTime, Utc};
use sqlx::{FromRow, PgConnection};

use super::{sha256_hex, token_urlsafe};

pub const INVITE_MAX_DAYS: i32 = 30;
pub const RESET_MAX_HOURS: i32 = 72;

#[derive(Clone, Debug, FromRow)]
pub struct AccessLink {
    pub id: i64,
    pub kind: String,
    pub role: Option<String>,
    pub user_id: Option<i64>,
    pub note: Option<String>,
    pub created_by_id: Option<i64>,
    pub created_at: DateTime<Utc>,
    pub expires_at: DateTime<Utc>,
    pub used_at: Option<DateTime<Utc>>,
    pub used_by_id: Option<i64>,
    pub revoked_at: Option<DateTime<Utc>>,
}

const COLUMNS: &str = "id, kind, role, user_id, note, created_by_id, created_at, expires_at, \
                       used_at, used_by_id, revoked_at";

impl AccessLink {
    /// pending, used, revoked or expired.
    pub fn status(&self, now: DateTime<Utc>) -> &'static str {
        if self.used_at.is_some() {
            "used"
        } else if self.revoked_at.is_some() {
            "revoked"
        } else if self.expires_at <= now {
            "expired"
        } else {
            "pending"
        }
    }
}

/// A new link and its token, shown to the manager once and never stored.
pub struct IssuedLink {
    pub link: AccessLink,
    pub token: String,
}

pub async fn issue_invite(
    db: &mut PgConnection,
    role: &str,
    days: i32,
    created_by: i64,
    note: Option<&str>,
) -> sqlx::Result<IssuedLink> {
    let token = token_urlsafe(32);
    let link = sqlx::query_as(&format!(
        "INSERT INTO access_link (kind, token_hash, role, note, created_by_id, expires_at) \
         VALUES ('invite', $1, $2, $3, $4, now() + make_interval(days => $5)) RETURNING {COLUMNS}"
    ))
    .bind(sha256_hex(&token))
    .bind(role)
    .bind(note)
    .bind(created_by)
    .bind(days)
    .fetch_one(db)
    .await?;
    Ok(IssuedLink { link, token })
}

/// Issue a reset link. Older unused reset links for the member are revoked,
/// and their request for one (from the sign-in page) is answered.
pub async fn issue_password_reset(
    db: &mut PgConnection,
    user_id: i64,
    hours: i32,
    created_by: i64,
) -> sqlx::Result<IssuedLink> {
    sqlx::query("UPDATE app_user SET reset_requested_at = NULL WHERE id = $1")
        .bind(user_id)
        .execute(&mut *db)
        .await?;
    sqlx::query(
        "UPDATE access_link SET revoked_at = now() \
         WHERE kind = 'password_reset' AND user_id = $1 AND used_at IS NULL AND revoked_at IS NULL",
    )
    .bind(user_id)
    .execute(&mut *db)
    .await?;
    let token = token_urlsafe(32);
    let link = sqlx::query_as(&format!(
        "INSERT INTO access_link (kind, token_hash, user_id, created_by_id, expires_at) \
         VALUES ('password_reset', $1, $2, $3, now() + make_interval(hours => $4)) RETURNING {COLUMNS}"
    ))
    .bind(sha256_hex(&token))
    .bind(user_id)
    .bind(created_by)
    .bind(hours)
    .fetch_one(&mut *db)
    .await?;
    Ok(IssuedLink { link, token })
}

/// Look up a link without consuming it (to render the right form).
pub async fn find_usable_link(db: &mut PgConnection, token: &str) -> sqlx::Result<Option<AccessLink>> {
    let link: Option<AccessLink> =
        sqlx::query_as(&format!("SELECT {COLUMNS} FROM access_link WHERE token_hash = $1"))
            .bind(sha256_hex(token))
            .fetch_optional(db)
            .await?;
    Ok(link.filter(|l| l.status(Utc::now()) == "pending"))
}

/// Mark a pending link used; None when unknown, used, revoked or expired.
///
/// One conditional UPDATE, so concurrent redemptions can't both win. The
/// caller's transaction decides: if it rolls back, the link stays usable.
pub async fn consume_link(
    db: &mut PgConnection,
    token: &str,
    kind: &str,
) -> sqlx::Result<Option<AccessLink>> {
    sqlx::query_as(&format!(
        "UPDATE access_link SET used_at = now() \
         WHERE token_hash = $1 AND kind = $2 AND used_at IS NULL AND revoked_at IS NULL \
         AND expires_at > now() RETURNING {COLUMNS}"
    ))
    .bind(sha256_hex(token))
    .bind(kind)
    .fetch_optional(db)
    .await
}

pub async fn set_used_by(db: &mut PgConnection, link_id: i64, user_id: i64) -> sqlx::Result<()> {
    sqlx::query("UPDATE access_link SET used_by_id = $2 WHERE id = $1")
        .bind(link_id)
        .bind(user_id)
        .execute(db)
        .await?;
    Ok(())
}
