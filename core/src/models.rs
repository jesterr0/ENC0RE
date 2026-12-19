//! Rows shared across modules. Module-specific rows live with their module.

use chrono::{DateTime, Utc};
use serde::Serialize;
use sqlx::{FromRow, PgExecutor};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    Admin,
    Manager,
    Member,
}

impl Role {
    pub fn as_str(self) -> &'static str {
        match self {
            Role::Admin => "admin",
            Role::Manager => "manager",
            Role::Member => "member",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "admin" => Some(Role::Admin),
            "manager" => Some(Role::Manager),
            "member" => Some(Role::Member),
            _ => None,
        }
    }
}

impl TryFrom<String> for Role {
    type Error = String;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        Role::parse(&value).ok_or_else(|| format!("unknown role {value:?}"))
    }
}

/// `app_user`: members, managers and admins.
#[derive(Clone, Debug, FromRow)]
pub struct User {
    pub id: i64,
    pub username: String,
    pub email: Option<String>,
    pub password_hash: String,
    #[sqlx(try_from = "String")]
    pub role: Role,
    pub is_active: bool,
    pub created_at: DateTime<Utc>,
    pub last_login_at: Option<DateTime<Utc>>,
    pub last_seen_at: Option<DateTime<Utc>>,
    pub reset_requested_at: Option<DateTime<Utc>>,
    pub theme_id: Option<i64>,
    pub builtin_theme: bool,
    pub color_scheme: Option<String>,
    pub time_zone: Option<String>,
    pub date_format: Option<String>,
    pub seasonal_effects: bool,
    pub avatar: Option<String>,
    pub custom_css: String,
    pub totp_secret: Option<String>,
    pub totp_pending_secret: Option<String>,
    pub totp_enabled_at: Option<DateTime<Utc>>,
    pub totp_last_step: Option<i64>,
}

pub const USER_COLUMNS: &str = "id, username, email, password_hash, role, is_active, created_at, \
    last_login_at, last_seen_at, reset_requested_at, theme_id, builtin_theme, color_scheme, \
    time_zone, date_format, seasonal_effects, avatar, custom_css, totp_secret, \
    totp_pending_secret, totp_enabled_at, totp_last_step";

impl User {
    pub fn is_admin(&self) -> bool {
        self.role == Role::Admin
    }

    pub fn is_staff(&self) -> bool {
        matches!(self.role, Role::Admin | Role::Manager)
    }

    pub fn two_factor_enabled(&self) -> bool {
        self.totp_secret.is_some()
    }

    pub async fn by_id<'e>(db: impl PgExecutor<'e>, id: i64) -> sqlx::Result<Option<User>> {
        sqlx::query_as(&format!("SELECT {USER_COLUMNS} FROM app_user WHERE id = $1"))
            .bind(id)
            .fetch_optional(db)
            .await
    }

    /// Usernames are unique regardless of case.
    pub async fn by_username<'e>(
        db: impl PgExecutor<'e>,
        username: &str,
    ) -> sqlx::Result<Option<User>> {
        sqlx::query_as(&format!(
            "SELECT {USER_COLUMNS} FROM app_user WHERE lower(username) = lower($1)"
        ))
        .bind(username)
        .fetch_optional(db)
        .await
    }
}

/// `^[A-Za-z0-9_.-]{2,64}$`
pub fn valid_username(username: &str) -> bool {
    (2..=64).contains(&username.len())
        && username.chars().all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
}

/// `^[^\s@\x00]+@[^\s@\x00]+\.[^\s@\x00]+$`
pub fn valid_email(email: &str) -> bool {
    let plain = |s: &str| !s.is_empty() && !s.chars().any(|c| c.is_whitespace() || c == '@' || c == '\0');
    let Some((local, domain)) = email.split_once('@') else {
        return false;
    };
    // The domain needs a dot with plain text on both sides; the regex backtracks,
    // so any dot that leaves both sides non-empty will do.
    plain(local)
        && !domain.contains('@')
        && domain.char_indices().any(|(i, c)| c == '.' && plain(&domain[..i]) && plain(&domain[i + 1..]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn usernames() {
        assert!(valid_username("ab"));
        assert!(valid_username("Some_user.name-1"));
        assert!(!valid_username("a"));
        assert!(!valid_username("has space"));
        assert!(!valid_username(&"x".repeat(65)));
        assert!(!valid_username("ünï"));
    }

    #[test]
    fn emails() {
        assert!(valid_email("a@b.c"));
        assert!(valid_email("first.last@sub.example.org"));
        assert!(!valid_email("a@b"));
        assert!(!valid_email("a@@b.c"));
        assert!(!valid_email("a b@c.d"));
        assert!(!valid_email("@b.c"));
        assert!(!valid_email("a@.c"));
        assert!(!valid_email("a@b."));
    }

    #[test]
    fn roles_round_trip() {
        for role in [Role::Admin, Role::Manager, Role::Member] {
            assert_eq!(Role::parse(role.as_str()), Some(role));
        }
        assert_eq!(Role::parse("owner"), None);
    }
}
