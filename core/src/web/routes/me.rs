//! What the frontend needs on load (`MeOut`): the member, their appearance,
//! the CSRF token, and which optional modules are on with the member's badge
//! counts. Shared by GET /api/session and every route that signs someone in.

use chrono::{DateTime, Utc};
use crate::time::Ts;
use serde::Serialize;
use sqlx::PgConnection;

use crate::models::{Role, User};
use crate::settings;
use crate::web::session::two_factor_setup_required;

/// The appearance API's theme_id for "the built-in theme, whatever the site default".
pub const BUILTIN_THEME: i64 = 0;

#[derive(Serialize)]
pub struct UserOut {
    pub id: i64,
    pub username: String,
    pub role: Role,
    pub avatar_url: Option<String>,
}

impl UserOut {
    pub fn of(user: &User) -> Self {
        Self {
            id: user.id,
            username: user.username.clone(),
            role: user.role,
            avatar_url: avatar_url(user),
        }
    }
}

pub fn avatar_url(user: &User) -> Option<String> {
    user.avatar.as_ref().map(|name| format!("/media/{name}"))
}

#[derive(Serialize)]
pub struct Appearance {
    pub theme_id: Option<i64>,
    pub color_scheme: Option<String>,
    pub css_url: Option<String>,
    pub seasonal_effects: bool,
    pub time_zone: Option<String>,
    pub date_format: Option<String>,
}

#[derive(Serialize)]
pub struct MeOut {
    pub user: Option<UserOut>,
    pub appearance: Option<Appearance>,
    pub csrf_token: Option<String>,
    pub needs_setup: bool,
    pub group_name: String,
    pub contribution_enabled: bool,
    pub tools_enabled: bool,
    pub tools_acknowledgments: bool,
    pub tools_outdated: i64,
    pub tools_important_outdated: i64,
    pub forum_enabled: bool,
    pub forum_moderator: bool,
    pub forum_unread: i64,
    pub two_factor_enabled: bool,
    pub two_factor_setup_required: bool,
    pub requests_enabled: bool,
    pub requests_open: i64,
    pub requests_strip: bool,
    pub nav_hidden: Vec<String>,
    pub reset_requests: i64,
}

pub async fn me_out(
    db: &mut PgConnection,
    user: Option<&User>,
    csrf_token: Option<String>,
) -> sqlx::Result<MeOut> {
    let needs_setup: bool =
        sqlx::query_scalar("SELECT NOT EXISTS (SELECT 1 FROM app_user)").fetch_one(&mut *db).await?;
    let group_name = settings::get_str(&mut *db, "group.name").await?;
    let appearance = match user {
        Some(user) => Some(appearance(db, user).await?),
        None => None,
    };

    let tools_enabled = settings::get_bool(&mut *db, "tools.enabled").await?;
    let tools_acknowledgments =
        tools_enabled && settings::get_bool(&mut *db, "tools.acknowledgments").await?;
    let (tools_outdated, tools_important_outdated) = match user {
        Some(user) if tools_acknowledgments => tools_outdated_counts(db, user.id).await?,
        _ => (0, 0),
    };

    let forum_enabled = settings::get_bool(&mut *db, "forum.enabled").await?;
    let (forum_moderator, forum_unread) = match user {
        Some(user) if forum_enabled => {
            let viewer = ForumViewer::of(db, user).await?;
            (viewer.moderator, viewer.unread_count(db).await?)
        }
        _ => (false, 0),
    };

    let requests_enabled = match user {
        Some(_) => any_requests(db).await?,
        None => false,
    };
    let requests_open = if requests_enabled { open_requests(db).await? } else { 0 };
    let requests_strip =
        requests_open > 0 && settings::get_bool(&mut *db, "requests.strip").await?;

    let two_factor_setup_required = match user {
        Some(user) => two_factor_setup_required(&mut *db, user).await?,
        None => false,
    };
    let nav_hidden = match user {
        Some(_) => settings::nav_hidden(&mut *db).await?,
        None => Vec::new(),
    };
    let reset_requests = match user {
        Some(user) if user.is_admin() => {
            sqlx::query_scalar(
                "SELECT count(*) FROM app_user WHERE reset_requested_at IS NOT NULL AND is_active",
            )
            .fetch_one(&mut *db)
            .await?
        }
        _ => 0,
    };

    Ok(MeOut {
        user: user.map(UserOut::of),
        appearance,
        csrf_token,
        needs_setup,
        group_name,
        contribution_enabled: settings::get_bool(&mut *db, "contribution.enabled").await?,
        tools_enabled,
        tools_acknowledgments,
        tools_outdated,
        tools_important_outdated,
        forum_enabled,
        forum_moderator,
        forum_unread,
        two_factor_enabled: user.is_some_and(User::two_factor_enabled),
        two_factor_setup_required,
        requests_enabled,
        requests_open,
        requests_strip,
        nav_hidden,
        reset_requests,
    })
}

/// theme_id: None follows the site default, BUILTIN_THEME is the built-in theme.
pub async fn appearance(db: &mut PgConnection, user: &User) -> sqlx::Result<Appearance> {
    let personal = settings::get_bool(&mut *db, "branding.personal_css").await?;
    let text = if personal { user.custom_css.as_str() } else { "" };
    Ok(Appearance {
        theme_id: if user.builtin_theme { Some(BUILTIN_THEME) } else { user.theme_id },
        color_scheme: user.color_scheme.clone(),
        css_url: stylesheet_url("user", &user.id.to_string(), text),
        seasonal_effects: user.seasonal_effects,
        time_zone: user.time_zone.clone(),
        date_format: user.date_format.clone(),
    })
}

/// `/media/css/<kind>-<key>-<hash>.css`, or None for no text. The hash is of the
/// current text, so the URL can be cached forever and a stale one stops resolving.
pub fn stylesheet_url(kind: &str, key: &str, text: &str) -> Option<String> {
    (!text.is_empty()).then(|| format!("/media/css/{kind}-{key}-{}.css", &crate::auth::sha256_hex(text)[..16]))
}

/// (tools whose newest release the member hasn't confirmed, how many of those
/// newest releases are marked important).
pub async fn tools_outdated_counts(db: &mut PgConnection, member_id: i64) -> sqlx::Result<(i64, i64)> {
    sqlx::query_as(
        "SELECT count(*), coalesce(sum(CASE WHEN r.important THEN 1 ELSE 0 END), 0)::bigint \
         FROM (SELECT t.id, (SELECT max(id) FROM tool_release WHERE tool_id = t.id) AS latest \
               FROM tool t) l \
         JOIN tool_release r ON r.id = l.latest \
         WHERE NOT EXISTS (SELECT 1 FROM tool_ack a \
                           WHERE a.member_id = $1 AND a.tool_id = l.id AND a.release_id = l.latest)",
    )
    .bind(member_id)
    .fetch_one(db)
    .await
}

/// How the forum sees one member (the Python core's `forum.Viewer`).
pub struct ForumViewer {
    pub id: i64,
    pub moderator: bool,
    /// Nothing that happened before this is new to the member.
    pub baseline: Ts,
}

impl ForumViewer {
    pub async fn of(db: &mut PgConnection, user: &User) -> sqlx::Result<Self> {
        let mark: Option<DateTime<Utc>> =
            sqlx::query_scalar("SELECT read_before FROM forum_read_mark WHERE member_id = $1")
                .bind(user.id)
                .fetch_optional(&mut *db)
                .await?;
        Ok(Self {
            id: user.id,
            moderator: is_forum_moderator(db, user).await?,
            baseline: mark.map(Ts).unwrap_or(user.created_at),
        })
    }

    /// Published topics the member can see with posts they haven't seen.
    pub async fn unread_count(&self, db: &mut PgConnection) -> sqlx::Result<i64> {
        sqlx::query_scalar(
            "SELECT count(*) FROM forum_topic t \
             JOIN forum_category c ON c.id = t.category_id \
             LEFT JOIN forum_read r ON r.topic_id = t.id AND r.member_id = $1 \
             WHERE ($2 OR c.visibility = 'members') \
               AND t.state = 'published' AND t.last_post_at > $3 \
               AND (r.last_post_id IS NULL OR t.last_post_id > r.last_post_id)",
        )
        .bind(self.id)
        .bind(self.moderator)
        .bind(self.baseline)
        .fetch_one(db)
        .await
    }
}

/// Managers, and members with a "Forum moderator" label (decision 1).
pub async fn is_forum_moderator(db: &mut PgConnection, user: &User) -> sqlx::Result<bool> {
    if user.is_staff() {
        return Ok(true);
    }
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM member_label_assignment a \
         JOIN member_label l ON l.id = a.label_id \
         WHERE a.user_id = $1 AND l.forum_moderator)",
    )
    .bind(user.id)
    .fetch_one(db)
    .await
}

/// Whether any source has sent a request (members see: not withdrawn, not dismissed).
pub async fn any_requests(db: &mut PgConnection) -> sqlx::Result<bool> {
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM tracker_request \
         WHERE withdrawn_at IS NULL AND match_status <> 'dismissed')",
    )
    .fetch_one(db)
    .await
}

/// Open: the tracker says open, nothing withdrew or dismissed it, no release found.
pub const OPEN_REQUEST_SQL: &str = "status = 'open' AND match_status <> 'dismissed' \
    AND withdrawn_at IS NULL AND fulfilled_release_id IS NULL";

pub async fn open_requests(db: &mut PgConnection) -> sqlx::Result<i64> {
    sqlx::query_scalar(&format!("SELECT count(*) FROM tracker_request WHERE {OPEN_REQUEST_SQL}"))
        .fetch_one(db)
        .await
}
