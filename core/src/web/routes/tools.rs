//! Tools module routes (the Python core's `enc0re.tools` and
//! `enc0re.web.routes.tools`). Managers keep a list of tools, each with
//! versioned releases; a member ticks "I'm up to date" on a tool, which records
//! its newest release. Every route but the settings answers 404
//! `module_disabled` while the module is off, before any sign-in check.

use std::collections::HashMap;

use axum::body::Bytes;
use axum::extract::{FromRequestParts, RawQuery, State};
use axum::http::StatusCode;
use axum::http::request::Parts;
use axum::routing::{get, patch, post, put};
use axum::{Json, Router};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::markdown::render;
use crate::outbox;
use crate::settings;
use crate::time::Ts;
use crate::tool_files;
use crate::web::pyval::py_repr;
use crate::web::AppState;
use crate::web::pyval::{self, Loc, at, json_body, loc, py_strip};
use crate::web::routes::branding::{record_settings, settings_before};
use crate::web::routes::contribution::PathId;
use crate::web::routes::me::tools_outdated_counts;
use crate::web::routes::tool_files::{FileOut, checked_ids, set_files};
use crate::web::session::{Admin, CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/tools/settings", get(get_settings).patch(patch_settings))
        .route("/tools", get(get_tools).post(post_tool))
        .route("/tools/{tool_id}/ack", put(put_ack))
        .route("/tools/ack-all", post(post_ack_all))
        .route("/tools/{tool_id}", patch(patch_tool).delete(delete_tool))
        .route("/tools/order", put(put_order))
        .route("/tools/{tool_id}/releases", post(post_release))
        .route("/tools/releases/{release_id}", patch(patch_release).delete(delete_release))
        .route("/tools/preview", post(preview))
}

const MAX_TOOLS: usize = 200;
const MAX_NAME: usize = 100;
const MAX_DESCRIPTION: usize = 10_000;
const MAX_URL: usize = 500;
const MAX_VERSION: usize = 50;
const MAX_CHANGELOG: usize = 20_000;
const MAX_QUERY: usize = 200;
/// Slack over the stored limits, so the trimmed text is what gets checked.
const SLACK: usize = 1000;
/// One manager at a time changes tools, so the count and the unique name hold.
const TOOLS_LOCK: i64 = 7_340_009;

pub(super) fn error(status: StatusCode, code: &str, message: impl Into<String>) -> ApiError {
    ApiError::coded(status, code, message)
}

pub(super) fn invalid(message: impl Into<String>) -> ApiError {
    error(StatusCode::UNPROCESSABLE_ENTITY, "invalid", message)
}

async fn enabled(db: &mut PgConnection) -> sqlx::Result<bool> {
    settings::get_bool(db, "tools.enabled").await
}

/// Whether "I'm up to date" tracking is on.
async fn acknowledgments(db: &mut PgConnection) -> sqlx::Result<bool> {
    Ok(enabled(db).await? && settings::get_bool(db, "tools.acknowledgments").await?)
}

/// The module is on: checked before the sign-in, as FastAPI runs the route's
/// own dependencies first.
pub(super) struct Enabled;

impl FromRequestParts<AppState> for Enabled {
    type Rejection = ApiError;

    async fn from_request_parts(_parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let mut db = state.pool.acquire().await?;
        if enabled(&mut db).await? {
            Ok(Enabled)
        } else {
            Err(error(StatusCode::NOT_FOUND, "module_disabled", "The Tools module is off."))
        }
    }
}

/// Acknowledgments are on (after `Enabled`).
struct Acks;

impl FromRequestParts<AppState> for Acks {
    type Rejection = ApiError;

    async fn from_request_parts(_parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let mut db = state.pool.acquire().await?;
        if acknowledgments(&mut db).await? {
            Ok(Acks)
        } else {
            Err(error(StatusCode::NOT_FOUND, "acknowledgments_disabled", "Acknowledgments are off."))
        }
    }
}

// ---------------------------------------------------------------- settings

#[derive(Serialize)]
struct SettingsOut {
    enabled: bool,
    acknowledgments: bool,
}

async fn settings_out(db: &mut PgConnection) -> ApiResult<SettingsOut> {
    Ok(SettingsOut {
        enabled: settings::get_bool(&mut *db, "tools.enabled").await?,
        acknowledgments: settings::get_bool(&mut *db, "tools.acknowledgments").await?,
    })
}

async fn get_settings(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<SettingsOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(settings_out(&mut db).await?))
}

async fn patch_settings(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<SettingsOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = pyval::model(&mut errors, &base, &value) else { return Err(errors.into_error()) };
    let mut values = Vec::new();
    for name in ["enabled", "acknowledgments"] {
        if let Some(v) = obj.get(name).filter(|v| !v.is_null())
            && let Some(b) = pyval::boolean(&mut errors, &at(&base, name), v) {
            values.push((name, b));
        }
    }
    errors.finish()?;
    let keys = ["tools.enabled", "tools.acknowledgments"];
    let mut tx = state.pool.begin().await?;
    let before = settings_before(&mut tx, &keys).await?;
    for (name, b) in values {
        settings::set(&mut *tx, &format!("tools.{name}"), &json!(b), Some(authed.user.id)).await?;
    }
    record_settings(&mut tx, &authed.user, "settings.tools", &keys, &before, &[]).await?;
    let out = settings_out(&mut tx).await?;
    tx.commit().await?;
    Ok(Json(out))
}

// ---------------------------------------------------------------- reading

#[derive(FromRow)]
pub(super) struct ToolRow {
    pub(super) id: i64,
    name: String,
    description: String,
    download_url: Option<String>,
    position: i32,
}

#[derive(FromRow)]
struct ReleaseRow {
    id: i64,
    tool_id: i64,
    version: String,
    changelog: String,
    important: bool,
    announce: bool,
    author: Option<String>,
    created_at: Ts,
    edited_by: Option<String>,
    edited_at: Option<Ts>,
}

#[derive(Serialize)]
struct ReleaseOut {
    id: i64,
    version: String,
    changelog: String,
    changelog_html: String,
    important: bool,
    announce: bool,
    author: Option<String>,
    created_at: Ts,
    edited_by: Option<String>,
    edited_at: Option<Ts>,
    files: Vec<FileOut>,
}

#[derive(Serialize)]
struct ToolOut {
    id: i64,
    name: String,
    description: String,
    description_html: String,
    download_url: Option<String>,
    position: i32,
    releases: Vec<ReleaseOut>,
    /// True when there is no release yet, or when acknowledgments are off.
    up_to_date: bool,
    /// Managers only (0 otherwise): active members who confirmed the newest release.
    up_to_date_count: i64,
}

#[derive(Serialize)]
struct CountsOut {
    outdated: i64,
    important_outdated: i64,
}

#[derive(Serialize)]
struct ToolsOut {
    outdated: i64,
    important_outdated: i64,
    tools: Vec<ToolOut>,
    acknowledgments: bool,
    member_count: i64,
    limits: Map<String, Value>,
}

async fn counts(db: &mut PgConnection, member_id: i64) -> ApiResult<CountsOut> {
    if !acknowledgments(db).await? {
        return Ok(CountsOut { outdated: 0, important_outdated: 0 });
    }
    let (outdated, important_outdated) = tools_outdated_counts(db, member_id).await?;
    Ok(CountsOut { outdated, important_outdated })
}

/// LIKE wildcards in `q` taken literally.
fn like_pattern(q: &str) -> String {
    format!("%{}%", q.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_"))
}

async fn get_tools(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, RawQuery(raw): RawQuery) -> ApiResult<Json<ToolsOut>> {
    let params: HashMap<String, String> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let mut errors = ValidationErrors::default();
    let q = match params.get("q") {
        Some(v) => pyval::string(&mut errors, &loc(&["query", "q"]), &Value::String(v.clone()), 0, Some(MAX_QUERY)),
        None => Some(String::new()),
    };
    errors.finish()?;
    let q: String = py_strip(&q.unwrap_or_default()).chars().take(MAX_QUERY).collect();
    let user = &authed.user;
    let manager = user.is_staff();
    let mut db = state.pool.acquire().await?;
    let acks = acknowledgments(&mut db).await?;

    let tools: Vec<ToolRow> = if q.is_empty() {
        sqlx::query_as("SELECT id, name, description, download_url, position FROM tool ORDER BY position, id")
            .fetch_all(&mut *db)
            .await?
    } else {
        sqlx::query_as(
            "SELECT id, name, description, download_url, position FROM tool \
             WHERE name ILIKE $1 ESCAPE '\\' OR description ILIKE $1 ESCAPE '\\' OR id IN \
                 (SELECT tool_id FROM tool_release WHERE version ILIKE $1 ESCAPE '\\' OR changelog ILIKE $1 ESCAPE '\\') \
             ORDER BY position, id",
        )
        .bind(like_pattern(&q))
        .fetch_all(&mut *db)
        .await?
    };
    let ids: Vec<i64> = tools.iter().map(|t| t.id).collect();
    let releases: Vec<ReleaseRow> = sqlx::query_as(
        "SELECT r.id, r.tool_id, r.version, r.changelog, r.important, r.announce, a.username AS author, r.created_at, \
                e.username AS edited_by, r.edited_at \
         FROM tool_release r LEFT JOIN app_user a ON a.id = r.author_id LEFT JOIN app_user e ON e.id = r.edited_by \
         WHERE r.tool_id = ANY($1) ORDER BY r.id DESC",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await?;
    let release_ids: Vec<i64> = releases.iter().map(|r| r.id).collect();
    let mut files = tool_files::of_releases(&mut db, &release_ids).await?;
    let acked: HashMap<i64, i64> =
        sqlx::query_as::<_, (i64, i64)>("SELECT tool_id, release_id FROM tool_ack WHERE member_id = $1 AND tool_id = ANY($2)")
            .bind(user.id)
            .bind(&ids)
            .fetch_all(&mut *db)
            .await?
            .into_iter()
            .collect();
    let mut by_tool: HashMap<i64, Vec<ReleaseRow>> = HashMap::new();
    for r in releases {
        by_tool.entry(r.tool_id).or_default().push(r);
    }
    let latest: Vec<i64> = ids.iter().filter_map(|id| by_tool.get(id).and_then(|r| r.first()).map(|r| r.id)).collect();
    let up_to_date_counts: HashMap<i64, i64> = if manager && acks && !latest.is_empty() {
        sqlx::query_as::<_, (i64, i64)>(
            "SELECT a.release_id, count(*) FROM tool_ack a JOIN app_user u ON u.id = a.member_id \
             WHERE a.release_id = ANY($1) AND u.is_active GROUP BY a.release_id",
        )
        .bind(&latest)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect()
    } else {
        HashMap::new()
    };
    let tools = tools
        .into_iter()
        .map(|t| {
            let releases = by_tool.remove(&t.id).unwrap_or_default();
            let newest = releases.first().map(|r| r.id);
            let up_to_date = newest.is_none_or(|n| acked.get(&t.id) == Some(&n));
            ToolOut {
                id: t.id,
                description_html: render(&t.description),
                name: t.name,
                description: t.description,
                download_url: t.download_url,
                position: t.position,
                up_to_date_count: newest.and_then(|n| up_to_date_counts.get(&n).copied()).unwrap_or(0),
                releases: releases
                    .into_iter()
                    .map(|r| ReleaseOut {
                        id: r.id,
                        files: files.remove(&r.id).unwrap_or_default().into_iter().map(FileOut::from).collect(),
                        changelog_html: render(&r.changelog),
                        version: r.version,
                        changelog: r.changelog,
                        important: r.important,
                        announce: r.announce,
                        author: r.author,
                        created_at: r.created_at,
                        edited_by: r.edited_by,
                        edited_at: r.edited_at,
                    })
                    .collect(),
                up_to_date: up_to_date || !acks,
            }
        })
        .collect();
    let member_count = if manager && acks {
        sqlx::query_scalar("SELECT count(*) FROM app_user WHERE is_active").fetch_one(&mut *db).await?
    } else {
        0
    };
    let c = counts(&mut db, user.id).await?;
    let limits = Map::from_iter(
        [
            ("tools", MAX_TOOLS),
            ("name", MAX_NAME),
            ("description", MAX_DESCRIPTION),
            ("download_url", MAX_URL),
            ("version", MAX_VERSION),
            ("changelog", MAX_CHANGELOG),
            ("files", tool_files::MAX_FILES),
            ("file_bytes", tool_files::MAX_FILE_BYTES),
        ]
        .map(|(k, v)| (k.to_owned(), json!(v))),
    );
    Ok(Json(ToolsOut {
        outdated: c.outdated,
        important_outdated: c.important_outdated,
        tools,
        acknowledgments: acks,
        member_count,
        limits,
    }))
}

// ---------------------------------------------------------------- acknowledgments

pub(super) async fn tool(db: &mut PgConnection, tool_id: i64) -> ApiResult<ToolRow> {
    sqlx::query_as("SELECT id, name, description, download_url, position FROM tool WHERE id = $1")
        .bind(tool_id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| error(StatusCode::NOT_FOUND, "not_found", "No such tool."))
}

fn stale() -> ApiError {
    error(StatusCode::CONFLICT, "tool_updated", "A newer release came out. Reload to see it.")
}

async fn upsert_acks(db: &mut PgConnection, member_id: i64, releases: &[(i64, i64)]) -> sqlx::Result<()> {
    let tools: Vec<i64> = releases.iter().map(|r| r.0).collect();
    let ids: Vec<i64> = releases.iter().map(|r| r.1).collect();
    sqlx::query(
        "INSERT INTO tool_ack (member_id, tool_id, release_id) SELECT $1, t, r FROM unnest($2::bigint[], $3::bigint[]) AS x(t, r) \
         ON CONFLICT (member_id, tool_id) DO UPDATE SET release_id = excluded.release_id, acked_at = now()",
    )
    .bind(member_id)
    .bind(&tools)
    .bind(&ids)
    .execute(db)
    .await?;
    Ok(())
}

async fn latest_release_id(db: &mut PgConnection, tool_id: i64) -> sqlx::Result<Option<i64>> {
    sqlx::query_scalar("SELECT max(id) FROM tool_release WHERE tool_id = $1").bind(tool_id).fetch_one(db).await
}

async fn put_ack(
    _: Enabled,
    _: Acks,
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<Json<CountsOut>> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let release_id = match obj.get("release_id") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::int(&mut errors, &at(&base, "release_id"), v, None, None).map(Some),
        };
        let acked = match obj.get("acked") {
            None => Some(true),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "acked"), v),
        };
        if let (Some(r), Some(a)) = (release_id, acked) {
            parsed = Some((r, a));
        }
    }
    errors.finish()?;
    let (Some(tool_id), Some((release_id, acked))) = (id, parsed) else { unreachable!("checked above") };
    let user = &authed.user;
    let mut tx = state.pool.begin().await?;
    let tool = tool(&mut tx, tool_id).await?;
    if acked {
        // A tick names the release the member saw, so nobody confirms one they haven't seen.
        let Some(latest) = latest_release_id(&mut tx, tool.id).await? else {
            return Err(error(StatusCode::CONFLICT, "no_releases", "This tool has no releases yet."));
        };
        if release_id != Some(latest) {
            return Err(stale());
        }
        upsert_acks(&mut tx, user.id, &[(tool.id, latest)]).await?;
    } else {
        sqlx::query("DELETE FROM tool_ack WHERE member_id = $1 AND tool_id = $2")
            .bind(user.id)
            .bind(tool.id)
            .execute(&mut *tx)
            .await?;
    }
    let out = counts(&mut tx, user.id).await?;
    tx.commit().await?;
    Ok(Json(out))
}

/// `dict[int, int]` read from JSON: keys are strings parsed as ints.
fn releases_map(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<Vec<(i64, i64)>> {
    let Value::Object(m) = value else {
        errors.push_at(loc.clone(), "dict_type", "Input should be a valid dictionary");
        return None;
    };
    if m.len() > MAX_TOOLS {
        errors.push_at(loc.clone(), "too_long", format!("Dictionary should have at most {MAX_TOOLS} items after validation, not more"));
        return None;
    }
    let mut own = ValidationErrors::default();
    let mut out: Vec<(i64, i64)> = Vec::new();
    for (k, v) in m {
        let key = pyval::int(&mut own, &at(&at(loc, k.as_str()), "[key]"), &Value::String(k.clone()), None, None);
        let val = pyval::int(&mut own, &at(loc, k.as_str()), v, None, None);
        if let (Some(key), Some(val)) = (key, val) {
            // A later duplicate key wins, as in a Python dict.
            match out.iter_mut().find(|(t, _)| *t == key) {
                Some(entry) => entry.1 = val,
                None => out.push((key, val)),
            }
        }
    }
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    Some(out)
}

async fn post_ack_all(
    _: Enabled,
    _: Acks,
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    body: Bytes,
) -> ApiResult<Json<CountsOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let shown = pyval::model(&mut errors, &base, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "releases").and_then(|v| releases_map(&mut errors, &at(&base, "releases"), v))
    });
    errors.finish()?;
    let shown = shown.unwrap_or_default();
    let user = &authed.user;
    let mut tx = state.pool.begin().await?;
    // Confirm exactly the releases the page showed, or nothing.
    if !shown.is_empty() {
        let tools: Vec<i64> = shown.iter().map(|s| s.0).collect();
        let latest: HashMap<i64, i64> = sqlx::query_as::<_, (i64, i64)>(
            "SELECT tool_id, max(id) FROM tool_release WHERE tool_id = ANY($1) GROUP BY tool_id",
        )
        .bind(&tools)
        .fetch_all(&mut *tx)
        .await?
        .into_iter()
        .collect();
        if shown.iter().any(|(t, r)| latest.get(t) != Some(r)) {
            return Err(stale());
        }
        upsert_acks(&mut tx, user.id, &shown).await?;
    }
    let out = counts(&mut tx, user.id).await?;
    tx.commit().await?;
    Ok(Json(out))
}

// ---------------------------------------------------------------- managers: tools

#[derive(Serialize)]
struct ToolSavedOut {
    id: i64,
    name: String,
    description: String,
    download_url: Option<String>,
    position: i32,
}

impl From<ToolRow> for ToolSavedOut {
    fn from(t: ToolRow) -> Self {
        Self { id: t.id, name: t.name, description: t.description, download_url: t.download_url, position: t.position }
    }
}

/// Trimmed (as Python's `str.strip`), required or not, at most `limit` characters.
fn text(value: &str, name: &str, limit: usize, required: bool) -> ApiResult<String> {
    let value = py_strip(value);
    if required && value.is_empty() {
        return Err(invalid(format!("{name} is required.")));
    }
    if value.chars().count() > limit {
        return Err(invalid(format!("{name} is at most {limit} characters.")));
    }
    Ok(value.to_owned())
}

/// An http(s) link, as `urllib.parse.urlsplit` reads it; blank removes it.
fn download_url(value: Option<&str>) -> ApiResult<Option<String>> {
    let Some(value) = value.map(py_strip).filter(|v| !v.is_empty()) else { return Ok(None) };
    let bad = || invalid(format!("The download link must be an http(s) URL of at most {MAX_URL} characters."));
    if value.chars().count() > MAX_URL || value.chars().any(|c| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)) {
        return Err(bad());
    }
    let (scheme, rest) = value.split_once(':').ok_or_else(bad)?;
    let scheme_ok = scheme.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
        && scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c));
    if !scheme_ok || !matches!(scheme.to_ascii_lowercase().as_str(), "http" | "https") {
        return Err(bad());
    }
    let netloc = rest.strip_prefix("//").map(|r| r.split(['/', '?', '#']).next().unwrap_or_default()).unwrap_or_default();
    if netloc.is_empty() {
        return Err(bad());
    }
    Ok(Some(value.to_owned()))
}

async fn check_name(db: &mut PgConnection, name: &str, tool_id: Option<i64>) -> ApiResult<()> {
    let clash: Option<i64> = sqlx::query_scalar("SELECT id FROM tool WHERE lower(name) = $1 AND id <> $2")
        .bind(name.to_lowercase())
        .bind(tool_id.unwrap_or(0))
        .fetch_optional(db)
        .await?;
    match clash {
        Some(_) => Err(error(StatusCode::CONFLICT, "name_taken", format!("A tool named {} already exists.", py_repr(name)))),
        None => Ok(()),
    }
}

/// A string field with the slack over the stored limit; null when allowed.
fn field(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str, max: usize) -> Option<Option<String>> {
    match obj.get(name) {
        None => None,
        Some(Value::Null) => Some(None),
        Some(v) => pyval::string(errors, &at(base, name), v, 0, Some(max + SLACK)).map(Some),
    }
}

async fn post_tool(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, body: Bytes) -> ApiResult<(StatusCode, Json<ToolSavedOut>)> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let name = pyval::required(&mut errors, &base, obj, "name")
            .and_then(|v| pyval::string(&mut errors, &at(&base, "name"), v, 0, Some(MAX_NAME + SLACK)));
        let description = match obj.get("description") {
            None => Some(String::new()),
            Some(v) => pyval::string(&mut errors, &at(&base, "description"), v, 0, Some(MAX_DESCRIPTION + SLACK)),
        };
        let url = match obj.get("download_url") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::string(&mut errors, &at(&base, "download_url"), v, 0, Some(MAX_URL + SLACK)).map(Some),
        };
        if let (Some(n), Some(d), Some(u)) = (name, description, url) {
            parsed = Some((n, d, u));
        }
    }
    errors.finish()?;
    let Some((name, description, url)) = parsed else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(TOOLS_LOCK).execute(&mut *tx).await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM tool").fetch_one(&mut *tx).await?;
    if count >= MAX_TOOLS as i64 {
        return Err(error(StatusCode::CONFLICT, "limit_reached", format!("At most {MAX_TOOLS} tools.")));
    }
    let name = text(&name, "Name", MAX_NAME, true)?;
    check_name(&mut tx, &name, None).await?;
    let description = text(&description, "Description", MAX_DESCRIPTION, false)?;
    let url = download_url(url.as_deref())?;
    let saved: ToolRow = sqlx::query_as(
        "INSERT INTO tool (name, description, download_url, position) \
         VALUES ($1, $2, $3, (SELECT coalesce(max(position), 0) + 1 FROM tool)) \
         RETURNING id, name, description, download_url, position",
    )
    .bind(&name)
    .bind(&description)
    .bind(&url)
    .fetch_one(&mut *tx)
    .await?;
    activity::record_plain(&mut tx, Some(&authed.user), "tool.created", Target::new("tool", Some(saved.id), &saved.name)).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(saved.into())))
}

fn tool_fields(t: &ToolRow) -> Map<String, Value> {
    Map::from_iter([
        ("name".to_owned(), json!(t.name)),
        ("description".to_owned(), json!(t.description)),
        ("download_url".to_owned(), json!(t.download_url)),
    ])
}

async fn patch_tool(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<Json<ToolSavedOut>> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut fields = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        fields = Some((
            field(&mut errors, &base, obj, "name", MAX_NAME),
            field(&mut errors, &base, obj, "description", MAX_DESCRIPTION),
            field(&mut errors, &base, obj, "download_url", MAX_URL),
        ));
    }
    errors.finish()?;
    let (Some(tool_id), Some((name, description, url))) = (id, fields) else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    let current = tool(&mut tx, tool_id).await?;
    let before = tool_fields(&current);
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(TOOLS_LOCK).execute(&mut *tx).await?;
    // null only clears the link; a null name or description means "unchanged".
    let name = match name.flatten() {
        Some(n) => {
            let n = text(&n, "Name", MAX_NAME, true)?;
            check_name(&mut tx, &n, Some(tool_id)).await?;
            n
        }
        None => current.name,
    };
    let description = match description.flatten() {
        Some(d) => text(&d, "Description", MAX_DESCRIPTION, false)?,
        None => current.description,
    };
    let url = match url {
        Some(u) => download_url(u.as_deref())?,
        None => current.download_url,
    };
    let saved: ToolRow = sqlx::query_as(
        "UPDATE tool SET name = $2, description = $3, download_url = $4, updated_at = now() WHERE id = $1 \
         RETURNING id, name, description, download_url, position",
    )
    .bind(tool_id)
    .bind(&name)
    .bind(&description)
    .bind(&url)
    .fetch_one(&mut *tx)
    .await?;
    let diff = activity::changes(&before, &tool_fields(&saved), &["description"]);
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "tool.edited", Target::new("tool", Some(saved.id), &saved.name), details).await?;
    }
    tx.commit().await?;
    Ok(Json(saved.into()))
}

async fn delete_tool(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, PathId(id, errors): PathId) -> ApiResult<StatusCode> {
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let t = tool(&mut tx, id.unwrap_or_default()).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "tool.deleted", Target::new("tool", Some(t.id), &t.name)).await?;
    sqlx::query("DELETE FROM tool WHERE id = $1").bind(t.id).execute(&mut *tx).await?;
    tx.commit().await?;
    tool_files::sweep(&state.pool, &state.config.media_dir).await;
    Ok(StatusCode::NO_CONTENT)
}

async fn put_order(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, body: Bytes) -> ApiResult<StatusCode> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let ids = pyval::model(&mut errors, &base, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "ids").and_then(|v| {
            pyval::list(&mut errors, &at(&base, "ids"), v, 0, Some(MAX_TOOLS), |e, l, v| pyval::int(e, l, v, None, None))
        })
    });
    errors.finish()?;
    let ids = ids.unwrap_or_default();
    let mut tx = state.pool.begin().await?;
    let mut existing: Vec<i64> = sqlx::query_scalar("SELECT id FROM tool").fetch_all(&mut *tx).await?;
    let mut sent = ids.clone();
    sent.sort_unstable();
    sent.dedup();
    existing.sort_unstable();
    if sent.len() != ids.len() || sent != existing {
        return Err(invalid("Send every tool's id exactly once."));
    }
    sqlx::query("UPDATE tool SET position = x.n FROM unnest($1::bigint[]) WITH ORDINALITY AS x(id, n) WHERE tool.id = x.id")
        .bind(&ids)
        .execute(&mut *tx)
        .await?;
    activity::record_plain(&mut tx, Some(&authed.user), "tool.reordered", Target::site()).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- managers: releases

#[derive(Serialize, FromRow)]
struct ReleaseSavedOut {
    id: i64,
    tool_id: i64,
    version: String,
    changelog: String,
    important: bool,
    announce: bool,
    created_at: Ts,
    edited_at: Option<Ts>,
}

const RELEASE_COLUMNS: &str = "id, tool_id, version, changelog, important, announce, created_at, edited_at";

async fn release(db: &mut PgConnection, release_id: i64) -> ApiResult<ReleaseSavedOut> {
    sqlx::query_as(&format!("SELECT {RELEASE_COLUMNS} FROM tool_release WHERE id = $1"))
        .bind(release_id)
        .fetch_optional(db)
        .await?
        .ok_or_else(|| error(StatusCode::NOT_FOUND, "not_found", "No such release."))
}

async fn release_target(db: &mut PgConnection, release: &ReleaseSavedOut) -> sqlx::Result<Target> {
    let name: Option<String> =
        sqlx::query_scalar("SELECT name FROM tool WHERE id = $1").bind(release.tool_id).fetch_optional(db).await?;
    Ok(Target::new("tool_release", Some(release.id), format!("{} {}", name.as_deref().unwrap_or("tool"), release.version)))
}

async fn check_version(db: &mut PgConnection, tool_id: i64, version: &str, release_id: Option<i64>) -> ApiResult<()> {
    let clash: Option<i64> = sqlx::query_scalar("SELECT id FROM tool_release WHERE tool_id = $1 AND version = $2 AND id <> $3")
        .bind(tool_id)
        .bind(version)
        .bind(release_id.unwrap_or(0))
        .fetch_optional(db)
        .await?;
    match clash {
        Some(_) => Err(error(
            StatusCode::CONFLICT,
            "version_taken",
            format!("Version {} already exists for this tool.", py_repr(version)),
        )),
        None => Ok(()),
    }
}

async fn lock_tool(db: &mut PgConnection, tool_id: i64) -> sqlx::Result<()> {
    sqlx::query("SELECT id FROM tool WHERE id = $1 FOR UPDATE").bind(tool_id).execute(db).await?;
    Ok(())
}

async fn post_release(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<(StatusCode, Json<ReleaseSavedOut>)> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let version = pyval::required(&mut errors, &base, obj, "version")
            .and_then(|v| pyval::string(&mut errors, &at(&base, "version"), v, 0, Some(MAX_VERSION + SLACK)));
        let changelog = pyval::required(&mut errors, &base, obj, "changelog")
            .and_then(|v| pyval::string(&mut errors, &at(&base, "changelog"), v, 0, Some(MAX_CHANGELOG + SLACK)));
        let important = match obj.get("important") {
            None => Some(false),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "important"), v),
        };
        let announce = match obj.get("announce") {
            None => Some(true),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "announce"), v),
        };
        let file_ids = match obj.get("file_ids") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::list(&mut errors, &at(&base, "file_ids"), v, 0, None, |e, l, v| pyval::int(e, l, v, None, None)).map(Some),
        };
        if let (Some(v), Some(c), Some(i), Some(a), Some(f)) = (version, changelog, important, announce, file_ids) {
            parsed = Some((v, c, i, a, f));
        }
    }
    errors.finish()?;
    let (Some(tool_id), Some((version, changelog, important, announce, file_ids))) = (id, parsed) else { unreachable!("checked above") };
    let file_ids = checked_ids(file_ids.unwrap_or_default())?;
    let author = &authed.user;
    let mut tx = state.pool.begin().await?;
    let t = tool(&mut tx, tool_id).await?;
    // Lock the tool so two releases can't take the same version at once.
    lock_tool(&mut tx, t.id).await?;
    let version = text(&version, "Version", MAX_VERSION, true)?;
    check_version(&mut tx, t.id, &version, None).await?;
    let changelog = text(&changelog, "Changelog", MAX_CHANGELOG, true)?;
    let saved: ReleaseSavedOut = sqlx::query_as(&format!(
        "INSERT INTO tool_release (tool_id, version, changelog, important, announce, author_id) \
         VALUES ($1, $2, $3, $4, $5, $6) RETURNING {RELEASE_COLUMNS}"
    ))
    .bind(t.id)
    .bind(&version)
    .bind(&changelog)
    .bind(important)
    .bind(announce)
    .bind(author.id)
    .fetch_one(&mut *tx)
    .await?;
    set_files(&mut tx, t.id, saved.id, &saved.version, Some(&file_ids)).await?;
    let sections = Map::from_iter([
        (
            "tool".to_owned(),
            json!({"id": t.id, "name": t.name, "download_url": t.download_url, "path": format!("/tools#tool-{}", t.id)}),
        ),
        (
            "release".to_owned(),
            json!({
                "id": saved.id,
                "version": saved.version,
                "important": saved.important,
                "announce": saved.announce,
                "changelog": saved.changelog,
                "author": author.username,
                "created_at": outbox::iso(Some(&saved.created_at.0)),
            }),
        ),
    ]);
    outbox::publish_event(&mut tx, "tool.released", None, sections).await?;
    let target = release_target(&mut tx, &saved).await?;
    let mut details = Map::new();
    if saved.important {
        details.insert("important".into(), json!(true));
    }
    activity::record(&mut tx, Some(author), "tool.release_published", target, details).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(saved)))
}

async fn release_fields(db: &mut PgConnection, r: &ReleaseSavedOut) -> sqlx::Result<Map<String, Value>> {
    let files = tool_files::of_releases(db, &[r.id]).await?.remove(&r.id).unwrap_or_default();
    let files: Vec<String> = files.into_iter().map(|f| f.name).collect();
    Ok(Map::from_iter([
        ("version".to_owned(), json!(r.version)),
        ("changelog".to_owned(), json!(r.changelog)),
        ("important".to_owned(), json!(r.important)),
        ("files".to_owned(), json!(files.join(", "))),
    ]))
}

async fn patch_release(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<Json<ReleaseSavedOut>> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let version = field(&mut errors, &base, obj, "version", MAX_VERSION);
        let changelog = field(&mut errors, &base, obj, "changelog", MAX_CHANGELOG);
        let important = match obj.get("important") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "important"), v).map(Some),
        };
        let file_ids = match obj.get("file_ids") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::list(&mut errors, &at(&base, "file_ids"), v, 0, None, |e, l, v| pyval::int(e, l, v, None, None)).map(Some),
        };
        if let (Some(i), Some(f)) = (important, file_ids) {
            parsed = Some((version.flatten(), changelog.flatten(), i, f));
        }
    }
    errors.finish()?;
    let (Some(release_id), Some((version, changelog, important, file_ids))) = (id, parsed) else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    let current = release(&mut tx, release_id).await?;
    lock_tool(&mut tx, current.tool_id).await?;
    let before = release_fields(&mut tx, &current).await?;
    let file_ids = file_ids.map(checked_ids).transpose()?;
    let version = match version {
        Some(v) => {
            let v = text(&v, "Version", MAX_VERSION, true)?;
            check_version(&mut tx, current.tool_id, &v, Some(current.id)).await?;
            v
        }
        None => current.version,
    };
    let changelog = match changelog {
        Some(c) => text(&c, "Changelog", MAX_CHANGELOG, true)?,
        None => current.changelog,
    };
    let saved: ReleaseSavedOut = sqlx::query_as(&format!(
        "UPDATE tool_release SET version = $2, changelog = $3, important = $4, edited_at = now(), edited_by = $5 \
         WHERE id = $1 RETURNING {RELEASE_COLUMNS}"
    ))
    .bind(release_id)
    .bind(&version)
    .bind(&changelog)
    .bind(important.unwrap_or(current.important))
    .bind(authed.user.id)
    .fetch_one(&mut *tx)
    .await?;
    set_files(&mut tx, saved.tool_id, saved.id, &saved.version, file_ids.as_deref()).await?;
    let after = release_fields(&mut tx, &saved).await?;
    let diff = activity::changes(&before, &after, &["changelog"]);
    if !diff.is_empty() {
        let target = release_target(&mut tx, &saved).await?;
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "tool.release_edited", target, details).await?;
    }
    tx.commit().await?;
    if file_ids.is_some() {
        tool_files::sweep(&state.pool, &state.config.media_dir).await;
    }
    Ok(Json(saved))
}

async fn delete_release(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, PathId(id, errors): PathId) -> ApiResult<StatusCode> {
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let r = release(&mut tx, id.unwrap_or_default()).await?;
    let target = release_target(&mut tx, &r).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "tool.release_deleted", target).await?;
    sqlx::query("DELETE FROM tool_release WHERE id = $1").bind(r.id).execute(&mut *tx).await?;
    tx.commit().await?;
    tool_files::sweep(&state.pool, &state.config.media_dir).await;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- Markdown preview

#[derive(Serialize)]
struct PreviewOut {
    html: String,
}

async fn preview(_: Enabled, Manager(_): Manager, body: Bytes) -> ApiResult<Json<PreviewOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let text = pyval::model(&mut errors, &base, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "text")
            .and_then(|v| pyval::string(&mut errors, &at(&base, "text"), v, 0, Some(MAX_CHANGELOG + SLACK)))
    });
    errors.finish()?;
    Ok(Json(PreviewOut { html: render(&text.unwrap_or_default()) }))
}
