//! Forum module routes (the Python core's `enc0re.forum` and
//! `enc0re.web.routes.forum`).
//!
//! Categories hold topics; a topic is its first post plus replies. Managers,
//! and members holding a label with "Forum moderator" ticked, moderate
//! everything. A category can let only moderators start topics, switch
//! replies off, or be a staff room members can't see at all (404, as if it
//! didn't exist). A draft is seen only by its author and moderators until it
//! is published, which sends `forum.topic_published` once per topic.
//!
//! Unread: per member and topic, the newest post they have seen. A topic is
//! new when its last post is newer than that and newer than their baseline
//! (the last "Mark all read", or when they joined).
//!
//! Every route but the settings answers 404 `module_disabled` while the module
//! is off, before any sign-in check.

use std::collections::{HashMap, HashSet};

use axum::body::Bytes;
use axum::extract::{FromRequestParts, RawPathParams, RawQuery, State};
use axum::http::StatusCode;
use axum::http::request::Parts;
use axum::routing::{get, patch, post, put};
use axum::{Json, Router};
use regex::Regex;
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use unicode_normalization::UnicodeNormalization;

use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::markdown::render;
use crate::models::User;
use crate::outbox;
use crate::settings;
use crate::time::Ts;
use crate::web::pyval::py_repr;
use crate::web::AppState;
use crate::web::pyval::{self, Loc, at, json_body, loc, py_int, py_strip};
use crate::web::routes::branding::{record_settings, settings_before};
use crate::web::routes::me::ForumViewer;
use crate::web::session::{Admin, CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/forum/settings", get(get_settings).patch(patch_settings))
        .route("/forum/categories", get(get_categories).post(post_category))
        .route("/forum/categories/{category_id}", patch(patch_category).delete(delete_category))
        .route("/forum/categories/order", put(put_order))
        .route("/forum/categories/{slug}/topics", get(get_topics).post(post_topic))
        .route("/forum/titles/{media_type}/{tmdb_id}", get(get_title_topics))
        .route("/forum/topics/{topic_id}", get(get_topic).patch(patch_topic).delete(delete_topic))
        .route("/forum/topics/{topic_id}/publish", post(publish))
        .route("/forum/topics/{topic_id}/posts", post(post_reply))
        .route("/forum/posts/{post_id}", patch(patch_post))
        .route("/forum/posts/{post_id}/remove", post(remove_post))
        .route("/forum/posts/{post_id}/restore", post(restore_post))
        .route("/forum/topics/{topic_id}/read", post(post_read))
        .route("/forum/read-all", post(post_read_all))
        .route("/forum/search", get(get_search))
        .route("/forum/news", get(get_news))
        .route("/forum/news/{topic_id}/dismiss", post(dismiss_news))
        .route("/forum/preview", post(preview))
}

const MAX_CATEGORIES: usize = 50;
const MAX_CATEGORY_NAME: usize = 60;
const MAX_CATEGORY_DESCRIPTION: usize = 300;
const MAX_TITLE: usize = 150;
const MAX_BODY: usize = 20_000;
const MAX_QUERY: usize = 200;
const MAX_SEASON: i64 = 9999;
const TOPICS_PER_PAGE: i64 = 30;
const POSTS_PER_PAGE: i64 = 25;
const RESULTS_PER_PAGE: i64 = 25;
const NEWS_COUNT: i64 = 3;
const TITLE_TOPICS: i64 = 50;
const EXCERPT_CHARS: usize = 600;
const CATEGORY_LOCK: i64 = 7_340_010;
/// /forum/new and /forum/search are pages of their own.
const RESERVED_SLUGS: [&str; 2] = ["new", "search"];
/// Slack over the stored limits, so the trimmed text is what gets checked.
const SLACK: usize = 1000;
const AUDIENCES: [&str; 2] = ["members", "moderators"];
// ts_headline markers, swapped for <mark> after escaping.
const HL_START: &str = "\x02";
const HL_STOP: &str = "\x03";

fn error(status: StatusCode, code: &str, message: impl Into<String>) -> ApiError {
    ApiError::coded(status, code, message)
}

fn not_found(what: &str) -> ApiError {
    error(StatusCode::NOT_FOUND, "not_found", format!("No such {what}."))
}

fn forbidden(message: &str) -> ApiError {
    error(StatusCode::FORBIDDEN, "not_allowed", message)
}

fn conflict(code: &str, message: &str) -> ApiError {
    error(StatusCode::CONFLICT, code, message)
}

/// The module is on: checked before the sign-in, as FastAPI runs the route's
/// own dependencies first.
struct Enabled;

impl FromRequestParts<AppState> for Enabled {
    type Rejection = ApiError;

    async fn from_request_parts(_parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let mut db = state.pool.acquire().await?;
        if settings::get_bool(&mut *db, "forum.enabled").await? {
            Ok(Enabled)
        } else {
            Err(error(StatusCode::NOT_FOUND, "module_disabled", "The forum is off."))
        }
    }
}

/// Path parameters: ints are checked (as `int`), text kept; errors are kept
/// for the one 422 FastAPI gives for path, query and body.
struct Path {
    values: HashMap<String, String>,
    errors: ValidationErrors,
}

impl<S: Send + Sync> FromRequestParts<S> for Path {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, ApiError> {
        let raw = RawPathParams::from_request_parts(parts, state).await.map_err(|_| ApiError::not_found())?;
        Ok(Path { values: raw.iter().map(|(k, v)| (k.to_owned(), v.to_owned())).collect(), errors: ValidationErrors::default() })
    }
}

impl Path {
    fn int(&mut self, name: &str) -> i64 {
        let value = self.values.get(name).cloned().unwrap_or_default();
        py_int(&value).unwrap_or_else(|| {
            self.errors.push(&["path", name], "int_parsing", "Input should be a valid integer, unable to parse string as an integer");
            0
        })
    }

    fn text(&self, name: &str) -> String {
        self.values.get(name).cloned().unwrap_or_default()
    }
}

/// The last value of each query parameter, as Starlette reads them.
fn query(raw: Option<String>) -> HashMap<String, String> {
    url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect()
}

fn query_int(errors: &mut ValidationErrors, q: &HashMap<String, String>, name: &str, min: Option<i64>) -> Option<i64> {
    q.get(name).and_then(|v| pyval::int(errors, &loc(&["query", name]), &Value::String(v.clone()), min, None))
}

/// Python's `f"{n:,}"`.
fn thousands(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// Trimmed (as Python's `str.strip`), required or not, at most `limit` characters.
fn text(value: &str, name: &str, limit: usize, required: bool) -> ApiResult<String> {
    let value = py_strip(value);
    if required && value.is_empty() {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "invalid", format!("{name} is required.")));
    }
    if value.chars().count() > limit {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "invalid", format!("{name} is at most {} characters.", thousands(limit))));
    }
    Ok(value.to_owned())
}

fn body_text(value: &str) -> ApiResult<String> {
    text(value, "Post", MAX_BODY, true)
}

fn title_text(value: &str) -> ApiResult<String> {
    text(value, "Title", MAX_TITLE, true)
}

/// A string field with the slack over the stored limit; `None` when left out
/// or null.
fn opt_string(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str, max: usize) -> Option<Option<String>> {
    match obj.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::string(errors, &at(base, name), v, 0, Some(max + SLACK)).map(Some),
    }
}

fn req_string(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str, max: usize) -> Option<String> {
    pyval::required(errors, base, obj, name).and_then(|v| pyval::string(errors, &at(base, name), v, 0, Some(max + SLACK)))
}

fn opt_bool(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str) -> Option<Option<bool>> {
    match obj.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::boolean(errors, &at(base, name), v).map(Some),
    }
}

fn opt_int(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str) -> Option<Option<i64>> {
    match obj.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::int(errors, &at(base, name), v, None, None).map(Some),
    }
}

fn opt_audience(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, name: &str) -> Option<Option<String>> {
    match obj.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::literal(errors, &at(base, name), v, &AUDIENCES).map(Some),
    }
}

async fn viewer(db: &mut PgConnection, user: &User) -> sqlx::Result<ForumViewer> {
    ForumViewer::of(db, user).await
}

// ---------------------------------------------------------------- settings

#[derive(Serialize)]
struct SettingsOut {
    enabled: bool,
}

async fn get_settings(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<SettingsOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(SettingsOut { enabled: settings::get_bool(&mut *db, "forum.enabled").await? }))
}

async fn patch_settings(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<SettingsOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = pyval::model(&mut errors, &base, &value) else { return Err(errors.into_error()) };
    let enabled = opt_bool(&mut errors, &base, obj, "enabled");
    errors.finish()?;
    let keys = ["forum.enabled"];
    let mut tx = state.pool.begin().await?;
    let before = settings_before(&mut tx, &keys).await?;
    if let Some(Some(b)) = enabled {
        settings::set(&mut *tx, "forum.enabled", &json!(b), Some(authed.user.id)).await?;
    }
    record_settings(&mut tx, &authed.user, "settings.forum", &keys, &before, &[]).await?;
    let out = SettingsOut { enabled: settings::get_bool(&mut *tx, "forum.enabled").await? };
    tx.commit().await?;
    Ok(Json(out))
}

// ---------------------------------------------------------------- categories

#[derive(Clone, FromRow)]
struct Category {
    id: i64,
    name: String,
    slug: String,
    description: String,
    position: i32,
    topic_policy: String,
    visibility: String,
    replies_enabled: bool,
    is_news: bool,
    announce: bool,
}

const CATEGORY_COLUMNS: &str =
    "id, name, slug, description, position, topic_policy, visibility, replies_enabled, is_news, announce";

impl Category {
    fn visible_to(&self, v: &ForumViewer) -> bool {
        v.moderator || self.visibility == "members"
    }

    fn fields(&self) -> Map<String, Value> {
        Map::from_iter([
            ("name".to_owned(), json!(self.name)),
            ("description".to_owned(), json!(self.description)),
            ("topic_policy".to_owned(), json!(self.topic_policy)),
            ("visibility".to_owned(), json!(self.visibility)),
            ("replies_enabled".to_owned(), json!(self.replies_enabled)),
            ("is_news".to_owned(), json!(self.is_news)),
            ("announce".to_owned(), json!(self.announce)),
        ])
    }
}

#[derive(Serialize)]
struct CategoryBrief {
    id: i64,
    name: String,
    slug: String,
    description: String,
    topic_policy: String,
    visibility: String,
    replies_enabled: bool,
    is_news: bool,
    announce: bool,
    /// Whether the caller may start a topic here.
    can_start: bool,
}

fn brief(moderator: bool, c: &Category) -> CategoryBrief {
    CategoryBrief {
        id: c.id,
        name: c.name.clone(),
        slug: c.slug.clone(),
        description: c.description.clone(),
        topic_policy: c.topic_policy.clone(),
        visibility: c.visibility.clone(),
        replies_enabled: c.replies_enabled,
        is_news: c.is_news,
        announce: c.announce,
        can_start: moderator || c.topic_policy == "members",
    }
}

#[derive(Serialize, FromRow)]
struct LastOut {
    topic_id: i64,
    topic_title: String,
    author: Option<String>,
    at: Ts,
}

#[derive(Serialize)]
struct CategoryOut {
    #[serde(flatten)]
    brief: CategoryBrief,
    position: i32,
    topic_count: i64,
    post_count: i64,
    unread: i64,
    last: Option<LastOut>,
}

#[derive(Serialize)]
struct CategoriesOut {
    categories: Vec<CategoryOut>,
    moderator: bool,
    unread: i64,
    limits: Map<String, Value>,
}

async fn get_categories(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<CategoriesOut>> {
    let mut db = state.pool.acquire().await?;
    let v = viewer(&mut db, &authed.user).await?;
    let categories: Vec<Category> = sqlx::query_as(&format!(
        "SELECT {CATEGORY_COLUMNS} FROM forum_category WHERE ($1 OR visibility = 'members') ORDER BY position, id"
    ))
    .bind(v.moderator)
    .fetch_all(&mut *db)
    .await?;
    let ids: Vec<i64> = categories.iter().map(|c| c.id).collect();
    let counts: HashMap<i64, (i64, i64, i64)> = sqlx::query_as::<_, (i64, i64, i64, i64)>(
        "SELECT t.category_id, count(*), coalesce(sum(t.reply_count + 1), 0)::bigint, \
                count(*) FILTER (WHERE t.last_post_at > $3 AND (r.last_post_id IS NULL OR t.last_post_id > r.last_post_id)) \
         FROM forum_topic t LEFT JOIN forum_read r ON r.topic_id = t.id AND r.member_id = $2 \
         WHERE t.category_id = ANY($1) AND t.state = 'published' GROUP BY t.category_id",
    )
    .bind(&ids)
    .bind(v.id)
    .bind(v.baseline)
    .fetch_all(&mut *db)
    .await?
    .into_iter()
    .map(|(id, topics, posts, unread)| (id, (topics, posts, unread)))
    .collect();
    #[derive(FromRow)]
    struct Last {
        category_id: i64,
        #[sqlx(flatten)]
        last: LastOut,
    }
    let mut last: HashMap<i64, LastOut> = sqlx::query_as::<_, Last>(
        "SELECT l.category_id, l.id AS topic_id, l.title AS topic_title, u.username AS author, l.last_post_at AS at \
         FROM (SELECT DISTINCT ON (category_id) category_id, id, title, last_post_at, last_post_id FROM forum_topic \
               WHERE category_id = ANY($1) AND state = 'published' \
               ORDER BY category_id, last_post_at DESC, id DESC) l \
         LEFT JOIN forum_post p ON p.id = l.last_post_id LEFT JOIN app_user u ON u.id = p.author_id",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await?
    .into_iter()
    .map(|l| (l.category_id, l.last))
    .collect();
    let categories = categories
        .into_iter()
        .map(|c| {
            let (topic_count, post_count, unread) = counts.get(&c.id).copied().unwrap_or_default();
            CategoryOut { brief: brief(v.moderator, &c), position: c.position, topic_count, post_count, unread, last: last.remove(&c.id) }
        })
        .collect();
    let limits = Map::from_iter(
        [
            ("categories", MAX_CATEGORIES as i64),
            ("category_name", MAX_CATEGORY_NAME as i64),
            ("category_description", MAX_CATEGORY_DESCRIPTION as i64),
            ("title", MAX_TITLE as i64),
            ("body", MAX_BODY as i64),
            ("topics_per_page", TOPICS_PER_PAGE),
            ("posts_per_page", POSTS_PER_PAGE),
        ]
        .map(|(k, n)| (k.to_owned(), json!(n))),
    );
    let unread = v.unread_count(&mut db).await?;
    Ok(Json(CategoriesOut { categories, moderator: v.moderator, unread, limits }))
}

fn slug_base(name: &str) -> String {
    let ascii: String = name.nfkd().filter(char::is_ascii).collect::<String>().to_ascii_lowercase();
    let dashed = Regex::new("[^a-z0-9]+").expect("valid").replace_all(&ascii, "-").into_owned();
    let trimmed: String = dashed.trim_matches('-').chars().take(60).collect();
    let trimmed = trimmed.trim_matches('-');
    if trimmed.is_empty() { "category".to_owned() } else { trimmed.to_owned() }
}

async fn unique_slug(db: &mut PgConnection, name: &str, category_id: Option<i64>) -> sqlx::Result<String> {
    let base = slug_base(name);
    let mut taken: HashSet<String> =
        sqlx::query_scalar::<_, String>("SELECT slug FROM forum_category WHERE slug LIKE $1 || '%' AND id <> $2")
            .bind(&base)
            .bind(category_id.unwrap_or(0))
            .fetch_all(db)
            .await?
            .into_iter()
            .collect();
    taken.extend(RESERVED_SLUGS.map(str::to_owned));
    let (mut slug, mut n) = (base.clone(), 2);
    while taken.contains(&slug) {
        slug = format!("{base}-{n}");
        n += 1;
    }
    Ok(slug)
}

async fn category_name(db: &mut PgConnection, name: &str, category_id: Option<i64>) -> ApiResult<String> {
    let name = text(name, "Name", MAX_CATEGORY_NAME, true)?;
    let clash: Option<i64> = sqlx::query_scalar("SELECT id FROM forum_category WHERE lower(name) = $1 AND id <> $2")
        .bind(name.to_lowercase())
        .bind(category_id.unwrap_or(0))
        .fetch_optional(db)
        .await?;
    if clash.is_some() {
        return Err(conflict("name_taken", &format!("A category named {} already exists.", py_repr(&name))));
    }
    Ok(name)
}

/// The fields a category body may set, all optional here.
#[derive(Default)]
struct CategoryFields {
    name: Option<String>,
    description: Option<String>,
    topic_policy: Option<String>,
    visibility: Option<String>,
    replies_enabled: Option<bool>,
    is_news: Option<bool>,
    announce: Option<bool>,
}

/// The category body's fields after the name. `nullable`: null means
/// "unchanged" (a patch); otherwise null is refused as pydantic refuses it.
fn category_fields(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>, nullable: bool) -> Option<CategoryFields> {
    let name = if nullable { opt_string(errors, base, obj, "name", MAX_CATEGORY_NAME) } else { Some(None) };
    let refuse_null = |errors: &mut ValidationErrors, name: &str| -> bool {
        if nullable || !obj.get(name).is_some_and(Value::is_null) {
            return false;
        }
        match name {
            "description" => errors.push_at(at(base, name), "string_type", "Input should be a valid string"),
            "topic_policy" | "visibility" => {
                pyval::literal(errors, &at(base, name), &Value::Null, &AUDIENCES);
            }
            _ => errors.push_at(at(base, name), "bool_type", "Input should be a valid boolean"),
        }
        true
    };
    let description = if refuse_null(errors, "description") { None } else { opt_string(errors, base, obj, "description", MAX_CATEGORY_DESCRIPTION) };
    let topic_policy = if refuse_null(errors, "topic_policy") { None } else { opt_audience(errors, base, obj, "topic_policy") };
    let visibility = if refuse_null(errors, "visibility") { None } else { opt_audience(errors, base, obj, "visibility") };
    let replies_enabled = if refuse_null(errors, "replies_enabled") { None } else { opt_bool(errors, base, obj, "replies_enabled") };
    let is_news = if refuse_null(errors, "is_news") { None } else { opt_bool(errors, base, obj, "is_news") };
    let announce = if refuse_null(errors, "announce") { None } else { opt_bool(errors, base, obj, "announce") };
    Some(CategoryFields {
        name: name?,
        description: description?,
        topic_policy: topic_policy?,
        visibility: visibility?,
        replies_enabled: replies_enabled?,
        is_news: is_news?,
        announce: announce?,
    })
}

/// Apply the non-name fields to `c`, checking the description.
fn apply_category(c: &mut Category, f: CategoryFields) -> ApiResult<()> {
    if let Some(d) = f.description {
        c.description = text(&d, "Description", MAX_CATEGORY_DESCRIPTION, false)?;
    }
    if let Some(p) = f.topic_policy {
        c.topic_policy = p;
    }
    if let Some(v) = f.visibility {
        c.visibility = v;
    }
    if let Some(b) = f.replies_enabled {
        c.replies_enabled = b;
    }
    if let Some(b) = f.is_news {
        c.is_news = b;
    }
    if let Some(b) = f.announce {
        c.announce = b;
    }
    Ok(())
}

async fn save_category(db: &mut PgConnection, c: &Category) -> sqlx::Result<()> {
    sqlx::query(
        "UPDATE forum_category SET name = $2, slug = $3, description = $4, topic_policy = $5, visibility = $6, \
         replies_enabled = $7, is_news = $8, announce = $9 WHERE id = $1",
    )
    .bind(c.id)
    .bind(&c.name)
    .bind(&c.slug)
    .bind(&c.description)
    .bind(&c.topic_policy)
    .bind(&c.visibility)
    .bind(c.replies_enabled)
    .bind(c.is_news)
    .bind(c.announce)
    .execute(db)
    .await?;
    Ok(())
}

fn category_target(c: &Category) -> Target {
    Target::new("forum_category", Some(c.id), &c.name)
}

async fn post_category(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, body: Bytes) -> ApiResult<(StatusCode, Json<CategoryBrief>)> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let name = req_string(&mut errors, &base, obj, "name", MAX_CATEGORY_NAME);
        // Defaults stand in for left-out fields; null is refused here.
        let fields = category_fields(&mut errors, &base, obj, false);
        if let (Some(name), Some(fields)) = (name, fields) {
            parsed = Some((name, fields));
        }
    }
    errors.finish()?;
    let Some((name, fields)) = parsed else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(CATEGORY_LOCK).execute(&mut *tx).await?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM forum_category").fetch_one(&mut *tx).await?;
    if count >= MAX_CATEGORIES as i64 {
        return Err(conflict("limit_reached", &format!("At most {MAX_CATEGORIES} categories.")));
    }
    let name = category_name(&mut tx, &name, None).await?;
    let slug = unique_slug(&mut tx, &name, None).await?;
    let mut c = Category {
        id: 0,
        name,
        slug,
        description: String::new(),
        position: 0,
        topic_policy: "members".into(),
        visibility: "members".into(),
        replies_enabled: true,
        is_news: false,
        announce: false,
    };
    apply_category(&mut c, fields)?;
    let (id, position): (i64, i32) = sqlx::query_as(
        "INSERT INTO forum_category (name, slug, description, position, topic_policy, visibility, replies_enabled, is_news, announce) \
         VALUES ($1, $2, $3, (SELECT coalesce(max(position), 0) + 1 FROM forum_category), $4, $5, $6, $7, $8) RETURNING id, position",
    )
    .bind(&c.name)
    .bind(&c.slug)
    .bind(&c.description)
    .bind(&c.topic_policy)
    .bind(&c.visibility)
    .bind(c.replies_enabled)
    .bind(c.is_news)
    .bind(c.announce)
    .fetch_one(&mut *tx)
    .await?;
    c.id = id;
    c.position = position;
    activity::record_plain(&mut tx, Some(&authed.user), "forum.category_created", category_target(&c)).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(brief(true, &c))))
}

async fn category_by_id(db: &mut PgConnection, id: i64) -> sqlx::Result<Option<Category>> {
    sqlx::query_as(&format!("SELECT {CATEGORY_COLUMNS} FROM forum_category WHERE id = $1")).bind(id).fetch_optional(db).await
}

async fn patch_category(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, mut path: Path, body: Bytes) -> ApiResult<Json<CategoryBrief>> {
    let id = path.int("category_id");
    let mut errors = std::mem::take(&mut path.errors);
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let fields = pyval::model(&mut errors, &base, &value).and_then(|obj| category_fields(&mut errors, &base, obj, true));
    errors.finish()?;
    let Some(mut fields) = fields else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    let mut c = category_by_id(&mut tx, id).await?.ok_or_else(|| not_found("category"))?;
    let before = c.fields();
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(CATEGORY_LOCK).execute(&mut *tx).await?;
    if let Some(name) = fields.name.take() {
        c.name = category_name(&mut tx, &name, Some(c.id)).await?;
        c.slug = unique_slug(&mut tx, &c.name, Some(c.id)).await?;
    }
    apply_category(&mut c, fields)?;
    save_category(&mut tx, &c).await?;
    let diff = activity::changes(&before, &c.fields(), &[]);
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "forum.category_edited", category_target(&c), details).await?;
    }
    tx.commit().await?;
    Ok(Json(brief(true, &c)))
}

async fn delete_category(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, mut path: Path) -> ApiResult<StatusCode> {
    let id = path.int("category_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let c = category_by_id(&mut tx, id).await?.ok_or_else(|| not_found("category"))?;
    // Only an empty category: years of threads never go by accident.
    sqlx::query("SELECT id FROM forum_category WHERE id = $1 FOR UPDATE").bind(c.id).execute(&mut *tx).await?;
    let any: Option<i64> = sqlx::query_scalar("SELECT id FROM forum_topic WHERE category_id = $1 LIMIT 1")
        .bind(c.id)
        .fetch_optional(&mut *tx)
        .await?;
    if any.is_some() {
        return Err(conflict("category_not_empty", "Move or delete this category's topics first."));
    }
    sqlx::query("DELETE FROM forum_category WHERE id = $1").bind(c.id).execute(&mut *tx).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "forum.category_deleted", category_target(&c)).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn put_order(_: Enabled, State(state): State<AppState>, Manager(authed): Manager, body: Bytes) -> ApiResult<StatusCode> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let ids = pyval::model(&mut errors, &base, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "ids").and_then(|v| {
            pyval::list(&mut errors, &at(&base, "ids"), v, 0, Some(MAX_CATEGORIES), |e, l, v| pyval::int(e, l, v, None, None))
        })
    });
    errors.finish()?;
    let ids = ids.unwrap_or_default();
    let mut tx = state.pool.begin().await?;
    let mut existing: Vec<i64> = sqlx::query_scalar("SELECT id FROM forum_category FOR UPDATE").fetch_all(&mut *tx).await?;
    let mut sent = ids.clone();
    sent.sort_unstable();
    sent.dedup();
    existing.sort_unstable();
    if sent.len() != ids.len() || sent != existing {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "invalid", "Send every category's id exactly once."));
    }
    sqlx::query("UPDATE forum_category SET position = x.n FROM unnest($1::bigint[]) WITH ORDINALITY AS x(id, n) WHERE forum_category.id = x.id")
        .bind(&ids)
        .execute(&mut *tx)
        .await?;
    activity::record_plain(&mut tx, Some(&authed.user), "forum.categories_reordered", Target::site()).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- topics

#[derive(Clone, FromRow)]
struct Topic {
    id: i64,
    category_id: i64,
    title: String,
    author_id: Option<i64>,
    pinned: bool,
    locked: bool,
    state: String,
    first_post_id: Option<i64>,
    reply_count: i32,
}

const TOPIC_COLUMNS: &str = "id, category_id, title, author_id, pinned, locked, state, first_post_id, reply_count";

impl Topic {
    fn visible_to(&self, v: &ForumViewer) -> bool {
        v.moderator || self.state == "published" || self.author_id == Some(v.id)
    }
}

/// A topic the viewer can see (its category too), or 404 "No such topic.".
async fn topic(db: &mut PgConnection, v: &ForumViewer, topic_id: i64, lock: bool) -> ApiResult<Topic> {
    let lock = if lock { " FOR UPDATE" } else { "" };
    let t: Option<Topic> = sqlx::query_as(&format!("SELECT {TOPIC_COLUMNS} FROM forum_topic WHERE id = $1{lock}"))
        .bind(topic_id)
        .fetch_optional(&mut *db)
        .await?;
    let t = t.filter(|t| t.visible_to(v)).ok_or_else(|| not_found("topic"))?;
    let c = category_by_id(db, t.category_id).await?;
    if !c.is_some_and(|c| c.visible_to(v)) {
        return Err(not_found("topic"));
    }
    Ok(t)
}

async fn category_of(db: &mut PgConnection, t: &Topic) -> ApiResult<Category> {
    category_by_id(db, t.category_id).await?.ok_or_else(|| not_found("category"))
}

#[derive(Serialize)]
struct CategoryRef {
    id: i64,
    name: String,
    slug: String,
}

#[derive(Serialize)]
struct LinkOut {
    media_type: String,
    tmdb_id: i64,
    season: Option<i32>,
    /// From the catalog; null if the title has since left it.
    title: Option<String>,
    year: Option<i32>,
}

#[derive(Serialize)]
struct TopicRowOut {
    id: i64,
    title: String,
    category: CategoryRef,
    author: Option<String>,
    state: String,
    pinned: bool,
    locked: bool,
    created_at: Ts,
    published_at: Option<Ts>,
    reply_count: i32,
    last_post_id: Option<i64>,
    last_post_at: Ts,
    last_author: Option<String>,
    /// New posts since the member last read it.
    unread: bool,
    link: Option<LinkOut>,
}

#[derive(FromRow)]
struct RowData {
    id: i64,
    title: String,
    category_id: i64,
    category_name: String,
    category_slug: String,
    author: Option<String>,
    state: String,
    pinned: bool,
    locked: bool,
    created_at: Ts,
    published_at: Option<Ts>,
    reply_count: i32,
    last_post_id: Option<i64>,
    last_post_at: Ts,
    last_author: Option<String>,
    unread: bool,
    media_type: Option<String>,
    tmdb_id: Option<i64>,
    season: Option<i32>,
    link_title: Option<String>,
    link_year: Option<i32>,
}

impl From<RowData> for TopicRowOut {
    fn from(r: RowData) -> Self {
        let link = match (&r.media_type, r.tmdb_id) {
            (Some(m), Some(id)) if !m.is_empty() && id != 0 => {
                Some(LinkOut { media_type: m.clone(), tmdb_id: id, season: r.season, title: r.link_title, year: r.link_year })
            }
            _ => None,
        };
        TopicRowOut {
            id: r.id,
            title: r.title,
            category: CategoryRef { id: r.category_id, name: r.category_name, slug: r.category_slug },
            author: r.author,
            state: r.state,
            pinned: r.pinned,
            locked: r.locked,
            created_at: r.created_at,
            published_at: r.published_at,
            reply_count: r.reply_count,
            last_post_id: r.last_post_id,
            last_post_at: r.last_post_at,
            last_author: r.last_author,
            unread: r.unread,
            link,
        }
    }
}

/// Topic rows for the viewer: `$1` is the member, `$2` their baseline; the
/// caller's WHERE and ORDER follow, with its own parameters from `$3`.
const ROW_SELECT: &str = "SELECT t.id, t.title, t.category_id, c.name AS category_name, c.slug AS category_slug, \
        a.username AS author, t.state, t.pinned, t.locked, t.created_at, t.published_at, t.reply_count, \
        t.last_post_id, t.last_post_at, la.username AS last_author, \
        coalesce(t.state = 'published' AND t.last_post_at > $2 \
                 AND (r.last_post_id IS NULL OR t.last_post_id > r.last_post_id), false) AS unread, \
        t.media_type, t.tmdb_id, t.season, ct.title AS link_title, \
        extract(year FROM ct.release_date)::int AS link_year \
    FROM forum_topic t JOIN forum_category c ON c.id = t.category_id \
    LEFT JOIN forum_read r ON r.topic_id = t.id AND r.member_id = $1 \
    LEFT JOIN app_user a ON a.id = t.author_id \
    LEFT JOIN forum_post lp ON lp.id = t.last_post_id \
    LEFT JOIN app_user la ON la.id = lp.author_id \
    LEFT JOIN catalog_title ct ON ct.media_type = t.media_type AND ct.tmdb_id = t.tmdb_id";

async fn topic_row(db: &mut PgConnection, v: &ForumViewer, topic_id: i64) -> sqlx::Result<TopicRowOut> {
    let row: RowData = sqlx::query_as(&format!("{ROW_SELECT} WHERE t.id = $3"))
        .bind(v.id)
        .bind(v.baseline)
        .bind(topic_id)
        .fetch_one(db)
        .await?;
    Ok(row.into())
}

fn pages(total: i64, per_page: i64) -> i64 {
    ((total + per_page - 1) / per_page).max(1)
}

#[derive(Serialize)]
struct TopicsOut {
    category: CategoryBrief,
    topics: Vec<TopicRowOut>,
    page: i64,
    pages: i64,
    total: i64,
    moderator: bool,
}

async fn category_by_slug(db: &mut PgConnection, v: &ForumViewer, slug: &str) -> ApiResult<Category> {
    let c: Option<Category> = sqlx::query_as(&format!("SELECT {CATEGORY_COLUMNS} FROM forum_category WHERE slug = $1"))
        .bind(slug)
        .fetch_optional(db)
        .await?;
    c.filter(|c| c.visible_to(v)).ok_or_else(|| not_found("category"))
}

async fn get_topics(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, path: Path, RawQuery(raw): RawQuery) -> ApiResult<Json<TopicsOut>> {
    let mut errors = ValidationErrors::default();
    let page = query_int(&mut errors, &query(raw), "page", Some(1)).unwrap_or(1);
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let v = viewer(&mut db, &authed.user).await?;
    let c = category_by_slug(&mut db, &v, &path.text("slug")).await?;
    let visible = "t.category_id = $3 AND ($4 OR t.state = 'published' OR t.author_id = $1)";
    let total: i64 = sqlx::query_scalar(&format!(
        "SELECT count(*) FROM forum_topic t WHERE {} ",
        visible.replace("$3", "$2").replace("$4", "$3")
    ))
    .bind(v.id)
    .bind(c.id)
    .bind(v.moderator)
    .fetch_one(&mut *db)
    .await?;
    let rows: Vec<RowData> = sqlx::query_as(&format!(
        "{ROW_SELECT} WHERE {visible} ORDER BY t.pinned DESC, t.last_post_at DESC, t.id DESC LIMIT $5 OFFSET $6"
    ))
    .bind(v.id)
    .bind(v.baseline)
    .bind(c.id)
    .bind(v.moderator)
    .bind(TOPICS_PER_PAGE)
    .bind((page.max(1) - 1).saturating_mul(TOPICS_PER_PAGE))
    .fetch_all(&mut *db)
    .await?;
    Ok(Json(TopicsOut {
        category: brief(v.moderator, &c),
        topics: rows.into_iter().map(Into::into).collect(),
        page,
        pages: pages(total, TOPICS_PER_PAGE),
        total,
        moderator: v.moderator,
    }))
}

/// A title link in a body: `LinkIn` (media type, TMDB id, optional season).
fn link_in(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<(String, i64, Option<i64>)> {
    let Value::Object(obj) = value else {
        errors.push_at(loc.clone(), "model_attributes_type", "Input should be a valid dictionary or object to extract fields from");
        return None;
    };
    let media_type = pyval::required(errors, loc, obj, "media_type").and_then(|v| pyval::literal(errors, &at(loc, "media_type"), v, &["movie", "tv"]));
    let tmdb_id = pyval::required(errors, loc, obj, "tmdb_id").and_then(|v| pyval::int(errors, &at(loc, "tmdb_id"), v, None, None));
    let season = opt_int(errors, loc, obj, "season");
    Some((media_type?, tmdb_id?, season?))
}

/// (media_type, tmdb_id, season) of a catalog title.
async fn check_link(db: &mut PgConnection, link: (String, i64, Option<i64>)) -> ApiResult<(String, i64, Option<i32>)> {
    let (media_type, tmdb_id, season) = link;
    if season.is_some_and(|s| media_type != "tv" || !(0..=MAX_SEASON).contains(&s)) {
        return Err(error(
            StatusCode::UNPROCESSABLE_ENTITY,
            "invalid",
            format!("A season is only for a series, and between 0 and {MAX_SEASON}."),
        ));
    }
    let known: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2)")
        .bind(&media_type)
        .bind(tmdb_id)
        .fetch_one(db)
        .await?;
    if !known {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "unknown_title", "That title isn't in the catalog."));
    }
    Ok((media_type, tmdb_id, season.map(|s| s as i32)))
}

async fn mark_read_upto(db: &mut PgConnection, member_id: i64, topic_id: i64, post_id: i64) -> sqlx::Result<()> {
    sqlx::query(
        "INSERT INTO forum_read (member_id, topic_id, last_post_id) VALUES ($1, $2, $3) \
         ON CONFLICT (member_id, topic_id) DO UPDATE SET last_post_id = greatest(forum_read.last_post_id, excluded.last_post_id)",
    )
    .bind(member_id)
    .bind(topic_id)
    .bind(post_id)
    .execute(db)
    .await?;
    Ok(())
}

/// Make a topic visible, bump it to the top of its category and send
/// `forum.topic_published`. The only place a topic becomes visible, and a
/// topic is never unpublished, so the event goes out once per topic.
async fn publish_topic(db: &mut PgConnection, topic_id: i64) -> ApiResult<()> {
    let now: chrono::DateTime<chrono::Utc> = sqlx::query_scalar("SELECT now()").fetch_one(&mut *db).await?;
    let t: Topic = sqlx::query_as(&format!(
        "UPDATE forum_topic SET state = 'published', published_at = $2, last_post_at = $2 WHERE id = $1 RETURNING {TOPIC_COLUMNS}"
    ))
    .bind(topic_id)
    .bind(now)
    .fetch_one(&mut *db)
    .await?;
    let c = category_of(db, &t).await?;
    let first: String = sqlx::query_scalar("SELECT body FROM forum_post WHERE id = $1").bind(t.first_post_id).fetch_one(&mut *db).await?;
    let author = outbox::username(db, t.author_id).await?;
    let sections = Map::from_iter([
        (
            "category".to_owned(),
            json!({"id": c.id, "name": c.name, "slug": c.slug, "visibility": c.visibility, "news": c.is_news, "announce": c.announce}),
        ),
        (
            "topic".to_owned(),
            json!({
                "id": t.id,
                "title": t.title,
                "path": format!("/forum/{}/{}", c.slug, t.id),
                "author": author,
                "body": first,
                "published_at": outbox::iso(Some(&now)),
            }),
        ),
    ]);
    outbox::publish_event(db, "forum.topic_published", None, sections).await?;
    Ok(())
}

#[derive(Serialize)]
struct CreatedOut {
    id: i64,
    post_id: i64,
    category_slug: String,
    state: String,
}

async fn post_topic(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, path: Path, body: Bytes) -> ApiResult<(StatusCode, Json<CreatedOut>)> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let title = req_string(&mut errors, &base, obj, "title", MAX_TITLE);
        let text_ = req_string(&mut errors, &base, obj, "body", MAX_BODY);
        let draft = match obj.get("draft") {
            None => Some(false),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "draft"), v),
        };
        let link = match obj.get("link") {
            None | Some(Value::Null) => Some(None),
            Some(v) => link_in(&mut errors, &at(&base, "link"), v).map(Some),
        };
        if let (Some(t), Some(b), Some(d), Some(l)) = (title, text_, draft, link) {
            parsed = Some((t, b, d, l));
        }
    }
    errors.finish()?;
    let Some((title, body_text_in, draft, link)) = parsed else { unreachable!("checked above") };
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let c = category_by_slug(&mut tx, &v, &path.text("slug")).await?;
    if c.topic_policy == "moderators" && !v.moderator {
        return Err(forbidden("Only moderators start topics in this category."));
    }
    let (media_type, tmdb_id, season) = match link {
        Some(l) => {
            let (m, i, s) = check_link(&mut tx, l).await?;
            (Some(m), Some(i), s)
        }
        None => (None, None, None),
    };
    let title = title_text(&title)?;
    let topic_id: i64 = sqlx::query_scalar(
        "INSERT INTO forum_topic (category_id, title, author_id, state, media_type, tmdb_id, season) \
         VALUES ($1, $2, $3, 'draft', $4, $5, $6) RETURNING id",
    )
    .bind(c.id)
    .bind(&title)
    .bind(v.id)
    .bind(&media_type)
    .bind(tmdb_id)
    .bind(season)
    .fetch_one(&mut *tx)
    .await?;
    let body = body_text(&body_text_in)?;
    let post_id: i64 = sqlx::query_scalar("INSERT INTO forum_post (topic_id, author_id, body) VALUES ($1, $2, $3) RETURNING id")
        .bind(topic_id)
        .bind(v.id)
        .bind(&body)
        .fetch_one(&mut *tx)
        .await?;
    sqlx::query("UPDATE forum_topic SET first_post_id = $2, last_post_id = $2 WHERE id = $1")
        .bind(topic_id)
        .bind(post_id)
        .execute(&mut *tx)
        .await?;
    if !draft {
        publish_topic(&mut tx, topic_id).await?;
    }
    mark_read_upto(&mut tx, v.id, topic_id, post_id).await?;
    tx.commit().await?;
    Ok((
        StatusCode::CREATED,
        Json(CreatedOut { id: topic_id, post_id, category_slug: c.slug, state: if draft { "draft" } else { "published" }.into() }),
    ))
}

#[derive(Serialize)]
struct TitleTopicsOut {
    topics: Vec<TopicRowOut>,
}

/// Published topics linked to a title, newest activity first.
async fn get_title_topics(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<Json<TitleTopicsOut>> {
    let media_type = path.text("media_type");
    let mut errors = ValidationErrors::default();
    let media_type = pyval::literal(&mut errors, &loc(&["path", "media_type"]), &Value::String(media_type), &["movie", "tv"]);
    let tmdb_id = path.int("tmdb_id");
    errors.extend(std::mem::take(&mut path.errors));
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let v = viewer(&mut db, &authed.user).await?;
    let rows: Vec<RowData> = sqlx::query_as(&format!(
        "{ROW_SELECT} WHERE t.media_type = $3 AND t.tmdb_id = $4 AND t.state = 'published' AND ($5 OR c.visibility = 'members') \
         ORDER BY t.last_post_at DESC, t.id DESC LIMIT $6"
    ))
    .bind(v.id)
    .bind(v.baseline)
    .bind(media_type)
    .bind(tmdb_id)
    .bind(v.moderator)
    .bind(TITLE_TOPICS)
    .fetch_all(&mut *db)
    .await?;
    Ok(Json(TitleTopicsOut { topics: rows.into_iter().map(Into::into).collect() }))
}

// ---------------------------------------------------------------- a topic's posts

#[derive(Serialize)]
struct RightsOut {
    reply: bool,
    edit: bool,
    moderate: bool,
    delete: bool,
    publish: bool,
}

fn rights(v: &ForumViewer, t: &Topic, c: &Category) -> RightsOut {
    let own = t.author_id == Some(v.id);
    let published = t.state == "published";
    RightsOut {
        reply: published && (v.moderator || (!t.locked && c.replies_enabled)),
        edit: v.moderator || (own && !t.locked),
        moderate: v.moderator,
        delete: v.moderator || (own && t.reply_count == 0),
        publish: !published && (v.moderator || own),
    }
}

#[derive(FromRow)]
struct Post {
    id: i64,
    topic_id: i64,
    author_id: Option<i64>,
    body: String,
    created_at: Ts,
    edited_at: Option<Ts>,
    removed_at: Option<Ts>,
}

const POST_COLUMNS: &str = "id, topic_id, author_id, body, created_at, edited_at, removed_at";

fn can_edit_post(v: &ForumViewer, t: &Topic, p: &Post) -> bool {
    v.moderator || (p.author_id == Some(v.id) && !t.locked && p.removed_at.is_none())
}

fn can_remove_post(v: &ForumViewer, t: &Topic, p: &Post) -> bool {
    if Some(p.id) == t.first_post_id || p.removed_at.is_some() {
        return false;
    }
    v.moderator || (p.author_id == Some(v.id) && !t.locked)
}

#[derive(Serialize)]
struct PostOut {
    id: i64,
    author: Option<String>,
    /// Empty for a removed post unless the caller moderates.
    body: String,
    body_html: String,
    created_at: Ts,
    edited_at: Option<Ts>,
    edited_by: Option<String>,
    removed: bool,
    removed_at: Option<Ts>,
    removed_by: Option<String>,
    first: bool,
    can_edit: bool,
    can_remove: bool,
    can_restore: bool,
}

#[derive(Serialize)]
struct TopicOut {
    topic: TopicRowOut,
    category: CategoryBrief,
    posts: Vec<PostOut>,
    page: i64,
    pages: i64,
    total: i64,
    first_unread_post_id: Option<i64>,
    rights: RightsOut,
}

async fn post_count(db: &mut PgConnection, topic_id: i64) -> sqlx::Result<i64> {
    sqlx::query_scalar("SELECT count(*) FROM forum_post WHERE topic_id = $1").bind(topic_id).fetch_one(db).await
}

/// The page a post is on.
async fn page_of(db: &mut PgConnection, topic_id: i64, post_id: i64) -> sqlx::Result<i64> {
    let position: i64 = sqlx::query_scalar("SELECT count(*) FROM forum_post WHERE topic_id = $1 AND id <= $2")
        .bind(topic_id)
        .bind(post_id)
        .fetch_one(db)
        .await?;
    Ok((position.max(1) + POSTS_PER_PAGE - 1) / POSTS_PER_PAGE)
}

/// The first post the member hasn't seen, newer than their baseline.
async fn first_unread(db: &mut PgConnection, v: &ForumViewer, topic_id: i64) -> sqlx::Result<Option<i64>> {
    sqlx::query_scalar(
        "SELECT min(p.id) FROM forum_post p WHERE p.topic_id = $1 AND p.created_at > $3 AND p.id > \
         coalesce((SELECT last_post_id FROM forum_read WHERE member_id = $2 AND topic_id = $1), 0)",
    )
    .bind(topic_id)
    .bind(v.id)
    .bind(v.baseline)
    .fetch_one(db)
    .await
}

/// The page holding `post_id` (it must belong to the topic), clamped to the
/// topic's pages.
async fn landing_page(db: &mut PgConnection, topic_id: i64, post_id: i64) -> ApiResult<i64> {
    let belongs: Option<i64> = sqlx::query_scalar("SELECT id FROM forum_post WHERE id = $1 AND topic_id = $2")
        .bind(post_id)
        .bind(topic_id)
        .fetch_optional(&mut *db)
        .await?;
    if belongs.is_none() {
        return Err(not_found("post"));
    }
    let last = pages(post_count(db, topic_id).await?, POSTS_PER_PAGE);
    Ok(page_of(db, topic_id, post_id).await?.clamp(1, last))
}

async fn get_topic(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path, RawQuery(raw): RawQuery) -> ApiResult<Json<TopicOut>> {
    let topic_id = path.int("topic_id");
    let mut errors = std::mem::take(&mut path.errors);
    let q = query(raw);
    let page = query_int(&mut errors, &q, "page", Some(1));
    let post_id = query_int(&mut errors, &q, "post", None);
    let unread = q.get("unread").and_then(|u| pyval::boolean(&mut errors, &loc(&["query", "unread"]), &Value::String(u.clone()))).unwrap_or(false);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, false).await?;
    let total = post_count(&mut tx, t.id).await?;
    let last_page = pages(total, POSTS_PER_PAGE);
    let first_new = if t.state == "published" { first_unread(&mut tx, &v, t.id).await? } else { None };
    let page = if let Some(post_id) = post_id {
        let belongs: Option<i64> = sqlx::query_scalar("SELECT id FROM forum_post WHERE id = $1 AND topic_id = $2")
            .bind(post_id)
            .bind(t.id)
            .fetch_optional(&mut *tx)
            .await?;
        if belongs.is_none() {
            return Err(not_found("post"));
        }
        Some(page_of(&mut tx, t.id, post_id).await?)
    } else if unread {
        Some(match first_new {
            Some(p) => page_of(&mut tx, t.id, p).await?,
            None => last_page,
        })
    } else {
        page
    };
    let page = page.unwrap_or(1).clamp(1, last_page);
    #[derive(FromRow)]
    struct Row {
        #[sqlx(flatten)]
        post: Post,
        author: Option<String>,
        editor: Option<String>,
        remover: Option<String>,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT p.id, p.topic_id, p.author_id, p.body, p.created_at, p.edited_at, p.removed_at, \
                a.username AS author, e.username AS editor, r.username AS remover \
         FROM forum_post p LEFT JOIN app_user a ON a.id = p.author_id LEFT JOIN app_user e ON e.id = p.edited_by \
         LEFT JOIN app_user r ON r.id = p.removed_by WHERE p.topic_id = $1 ORDER BY p.id LIMIT $2 OFFSET $3",
    )
    .bind(t.id)
    .bind(POSTS_PER_PAGE)
    .bind((page - 1) * POSTS_PER_PAGE)
    .fetch_all(&mut *tx)
    .await?;
    let c = category_of(&mut tx, &t).await?;
    let row = topic_row(&mut tx, &v, t.id).await?;
    tx.commit().await?;
    let posts = rows
        .into_iter()
        .map(|r| {
            let p = &r.post;
            let removed = p.removed_at.is_some();
            let shown = !removed || v.moderator;
            PostOut {
                id: p.id,
                author: r.author,
                body: if shown { p.body.clone() } else { String::new() },
                body_html: if shown { render(&p.body) } else { String::new() },
                created_at: p.created_at,
                edited_at: p.edited_at,
                edited_by: r.editor,
                removed,
                removed_at: p.removed_at,
                removed_by: r.remover,
                first: Some(p.id) == t.first_post_id,
                can_edit: can_edit_post(&v, &t, p),
                can_remove: can_remove_post(&v, &t, p),
                can_restore: removed && v.moderator,
            }
        })
        .collect();
    Ok(Json(TopicOut {
        topic: row,
        category: brief(v.moderator, &c),
        posts,
        page,
        pages: last_page,
        total,
        first_unread_post_id: first_new,
        rights: rights(&v, &t, &c),
    }))
}

fn topic_target(t: &Topic) -> Target {
    Target::new("forum_topic", Some(t.id), &t.title)
}

async fn moderation_state(db: &mut PgConnection, t: &Topic) -> sqlx::Result<Map<String, Value>> {
    let category = category_by_id(db, t.category_id).await?.map(|c| c.name);
    Ok(Map::from_iter([
        ("title".to_owned(), json!(t.title)),
        ("pinned".to_owned(), json!(t.pinned)),
        ("locked".to_owned(), json!(t.locked)),
        ("category".to_owned(), json!(category)),
    ]))
}

async fn patch_topic(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path, body: Bytes) -> ApiResult<Json<TopicRowOut>> {
    let topic_id = path.int("topic_id");
    let mut errors = std::mem::take(&mut path.errors);
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let title = opt_string(&mut errors, &base, obj, "title", MAX_TITLE);
        // Left out: unchanged; null: remove the link.
        let link = match obj.get("link") {
            None => Some(None),
            Some(Value::Null) => Some(Some(None)),
            Some(v) => link_in(&mut errors, &at(&base, "link"), v).map(|l| Some(Some(l))),
        };
        let pinned = opt_bool(&mut errors, &base, obj, "pinned");
        let locked = opt_bool(&mut errors, &base, obj, "locked");
        let category_id = opt_int(&mut errors, &base, obj, "category_id");
        if let (Some(a), Some(b), Some(c), Some(d), Some(e)) = (title, link, pinned, locked, category_id) {
            parsed = Some((a, b, c, d, e));
        }
    }
    errors.finish()?;
    let Some((title, link, pinned, locked, category_id)) = parsed else { unreachable!("checked above") };
    let user = &authed.user;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, user).await?;
    let mut t = topic(&mut tx, &v, topic_id, true).await?;
    let before = moderation_state(&mut tx, &t).await?;
    let mut link_value = None;
    if title.is_some() || link.is_some() {
        if !(v.moderator || (t.author_id == Some(v.id) && !t.locked)) {
            return Err(forbidden("You can only edit your own topics."));
        }
        if let Some(title) = &title {
            t.title = title_text(title)?;
        }
        if let Some(l) = link {
            link_value = Some(match l {
                Some(l) => {
                    let (m, i, s) = check_link(&mut tx, l).await?;
                    (Some(m), Some(i), s)
                }
                None => (None, None, None),
            });
        }
    }
    if (pinned.is_some() || locked.is_some() || category_id.is_some()) && !v.moderator {
        return Err(forbidden("Only moderators pin, lock or move topics."));
    }
    if let Some(p) = pinned {
        t.pinned = p;
    }
    if let Some(l) = locked {
        t.locked = l;
    }
    if let Some(cid) = category_id {
        if category_by_id(&mut tx, cid).await?.is_none() {
            return Err(not_found("category"));
        }
        t.category_id = cid;
    }
    sqlx::query("UPDATE forum_topic SET title = $2, pinned = $3, locked = $4, category_id = $5 WHERE id = $1")
        .bind(t.id)
        .bind(&t.title)
        .bind(t.pinned)
        .bind(t.locked)
        .bind(t.category_id)
        .execute(&mut *tx)
        .await?;
    if let Some((m, i, s)) = link_value {
        sqlx::query("UPDATE forum_topic SET media_type = $2, tmdb_id = $3, season = $4 WHERE id = $1")
            .bind(t.id)
            .bind(m)
            .bind(i)
            .bind(s)
            .execute(&mut *tx)
            .await?;
    }
    let diff = activity::changes(&before, &moderation_state(&mut tx, &t).await?, &[]);
    let moderated = ["pinned", "locked", "category"].iter().any(|k| diff.contains_key(*k));
    if moderated || (!diff.is_empty() && t.author_id != Some(v.id)) {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(user), "forum.topic_moderated", topic_target(&t), details).await?;
    }
    let row = topic_row(&mut tx, &v, t.id).await?;
    tx.commit().await?;
    Ok(Json(row))
}

async fn publish(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<Json<TopicRowOut>> {
    let topic_id = path.int("topic_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, true).await?;
    if t.state == "published" {
        return Err(conflict("already_published", "This topic is already published."));
    }
    if !(v.moderator || t.author_id == Some(v.id)) {
        return Err(forbidden("You can't do that here."));
    }
    publish_topic(&mut tx, t.id).await?;
    let row = topic_row(&mut tx, &v, t.id).await?;
    tx.commit().await?;
    Ok(Json(row))
}

async fn delete_topic(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<StatusCode> {
    let topic_id = path.int("topic_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, true).await?;
    let c = category_of(&mut tx, &t).await?;
    if !rights(&v, &t, &c).delete {
        return Err(forbidden("Only moderators delete a topic that has replies."));
    }
    sqlx::query("DELETE FROM forum_topic WHERE id = $1").bind(t.id).execute(&mut *tx).await?;
    if t.author_id != Some(v.id) {
        activity::record_plain(&mut tx, Some(&authed.user), "forum.topic_deleted", topic_target(&t)).await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- posts

#[derive(Serialize)]
struct PostSavedOut {
    id: i64,
    topic_id: i64,
    /// The page the post is on, to land there.
    page: i64,
}

fn post_body(errors: &mut ValidationErrors, value: &Value) -> Option<String> {
    let base = loc(&["body"]);
    pyval::model(errors, &base, value).and_then(|obj| req_string(errors, &base, obj, "body", MAX_BODY))
}

async fn post_reply(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path, body: Bytes) -> ApiResult<(StatusCode, Json<PostSavedOut>)> {
    let topic_id = path.int("topic_id");
    let mut errors = std::mem::take(&mut path.errors);
    let value = json_body(&body)?;
    let text_in = post_body(&mut errors, &value);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, true).await?;
    let c = category_of(&mut tx, &t).await?;
    if t.state != "published" {
        return Err(conflict("topic_draft", "Publish the topic before replying."));
    }
    if !v.moderator {
        if t.locked {
            return Err(conflict("topic_locked", "This topic is locked."));
        }
        if !c.replies_enabled {
            return Err(conflict("replies_disabled", "Replies are off in this category."));
        }
    }
    let body = body_text(&text_in.unwrap_or_default())?;
    let (post_id, created_at): (i64, Ts) =
        sqlx::query_as("INSERT INTO forum_post (topic_id, author_id, body) VALUES ($1, $2, $3) RETURNING id, created_at")
            .bind(t.id)
            .bind(v.id)
            .bind(&body)
            .fetch_one(&mut *tx)
            .await?;
    sqlx::query("UPDATE forum_topic SET last_post_id = $2, last_post_at = $3, reply_count = reply_count + 1 WHERE id = $1")
        .bind(t.id)
        .bind(post_id)
        .bind(created_at)
        .execute(&mut *tx)
        .await?;
    mark_read_upto(&mut tx, v.id, t.id, post_id).await?;
    let page = landing_page(&mut tx, t.id, post_id).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(PostSavedOut { id: post_id, topic_id: t.id, page })))
}

/// The post and its topic (locked), both visible to the viewer.
async fn post_and_topic(db: &mut PgConnection, v: &ForumViewer, post_id: i64) -> ApiResult<(Post, Topic)> {
    let p: Post = sqlx::query_as(&format!("SELECT {POST_COLUMNS} FROM forum_post WHERE id = $1"))
        .bind(post_id)
        .fetch_optional(&mut *db)
        .await?
        .ok_or_else(|| not_found("post"))?;
    let t = topic(db, v, p.topic_id, true).await?;
    Ok((p, t))
}

async fn patch_post(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path, body: Bytes) -> ApiResult<Json<PostSavedOut>> {
    let post_id = path.int("post_id");
    let mut errors = std::mem::take(&mut path.errors);
    let value = json_body(&body)?;
    let text_in = post_body(&mut errors, &value);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let (p, t) = post_and_topic(&mut tx, &v, post_id).await?;
    if !can_edit_post(&v, &t, &p) {
        if p.author_id == Some(v.id) && t.locked {
            return Err(conflict("topic_locked", "This topic is locked."));
        }
        return Err(forbidden("You can only edit your own posts."));
    }
    let body = body_text(&text_in.unwrap_or_default())?;
    sqlx::query("UPDATE forum_post SET body = $2, edited_at = now(), edited_by = $3 WHERE id = $1")
        .bind(p.id)
        .bind(&body)
        .bind(v.id)
        .execute(&mut *tx)
        .await?;
    if p.author_id != Some(v.id) {
        let mut details = Map::new();
        details.insert("post".into(), json!(p.id));
        details.insert("changes".into(), json!({"body": null}));
        activity::record(&mut tx, Some(&authed.user), "forum.post_edited", topic_target(&t), details).await?;
    }
    let page = landing_page(&mut tx, t.id, p.id).await?;
    tx.commit().await?;
    Ok(Json(PostSavedOut { id: p.id, topic_id: t.id, page }))
}

async fn remove_post(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<Json<PostSavedOut>> {
    let post_id = path.int("post_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let (p, t) = post_and_topic(&mut tx, &v, post_id).await?;
    if Some(p.id) == t.first_post_id {
        return Err(conflict("first_post", "Delete the topic to remove its first post."));
    }
    if p.removed_at.is_none() {
        if !can_remove_post(&v, &t, &p) {
            return Err(forbidden("You can only remove your own posts."));
        }
        sqlx::query("UPDATE forum_post SET removed_at = now(), removed_by = $2 WHERE id = $1")
            .bind(p.id)
            .bind(v.id)
            .execute(&mut *tx)
            .await?;
    }
    if p.author_id != Some(v.id) {
        let details = Map::from_iter([("post".to_owned(), json!(p.id))]);
        activity::record(&mut tx, Some(&authed.user), "forum.post_removed", topic_target(&t), details).await?;
    }
    let page = landing_page(&mut tx, t.id, p.id).await?;
    tx.commit().await?;
    Ok(Json(PostSavedOut { id: p.id, topic_id: t.id, page }))
}

async fn restore_post(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<Json<PostSavedOut>> {
    let post_id = path.int("post_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let (p, t) = post_and_topic(&mut tx, &v, post_id).await?;
    if !v.moderator {
        return Err(forbidden("Only moderators restore posts."));
    }
    sqlx::query("UPDATE forum_post SET removed_at = NULL, removed_by = NULL WHERE id = $1").bind(p.id).execute(&mut *tx).await?;
    let details = Map::from_iter([("post".to_owned(), json!(p.id))]);
    activity::record(&mut tx, Some(&authed.user), "forum.post_restored", topic_target(&t), details).await?;
    let page = landing_page(&mut tx, t.id, p.id).await?;
    tx.commit().await?;
    Ok(Json(PostSavedOut { id: p.id, topic_id: t.id, page }))
}

// ---------------------------------------------------------------- reading

#[derive(Serialize)]
struct UnreadOut {
    unread: i64,
}

async fn post_read(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path, body: Bytes) -> ApiResult<Json<UnreadOut>> {
    let topic_id = path.int("topic_id");
    let mut errors = std::mem::take(&mut path.errors);
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let post_id = pyval::model(&mut errors, &base, &value)
        .and_then(|obj| pyval::required(&mut errors, &base, obj, "post_id").and_then(|v| pyval::int(&mut errors, &at(&base, "post_id"), v, None, None)));
    errors.finish()?;
    let post_id = post_id.unwrap_or_default();
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, false).await?;
    let belongs: Option<i64> = sqlx::query_scalar("SELECT id FROM forum_post WHERE id = $1 AND topic_id = $2")
        .bind(post_id)
        .bind(t.id)
        .fetch_optional(&mut *tx)
        .await?;
    if belongs.is_none() {
        return Err(not_found("post"));
    }
    mark_read_upto(&mut tx, v.id, t.id, post_id).await?;
    let unread = v.unread_count(&mut tx).await?;
    tx.commit().await?;
    Ok(Json(UnreadOut { unread }))
}

async fn post_read_all(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, body: Bytes) -> ApiResult<Json<UnreadOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let category_id = pyval::model(&mut errors, &base, &value).and_then(|obj| opt_int(&mut errors, &base, obj, "category_id"));
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    match category_id.flatten().filter(|id| *id != 0) {
        Some(id) => {
            let c = category_by_id(&mut tx, id).await?.filter(|c| c.visible_to(&v)).ok_or_else(|| not_found("category"))?;
            sqlx::query(
                "INSERT INTO forum_read (member_id, topic_id, last_post_id) \
                 SELECT $1, id, last_post_id FROM forum_topic \
                 WHERE category_id = $2 AND state = 'published' AND last_post_id IS NOT NULL \
                 ON CONFLICT (member_id, topic_id) DO UPDATE \
                 SET last_post_id = greatest(forum_read.last_post_id, excluded.last_post_id)",
            )
            .bind(v.id)
            .bind(c.id)
            .execute(&mut *tx)
            .await?;
        }
        None => {
            sqlx::query(
                "INSERT INTO forum_read_mark (member_id, read_before) VALUES ($1, now()) \
                 ON CONFLICT (member_id) DO UPDATE SET read_before = now()",
            )
            .bind(v.id)
            .execute(&mut *tx)
            .await?;
        }
    }
    // A new baseline counts from now; read it again for this answer.
    let unread = viewer(&mut tx, &authed.user).await?.unread_count(&mut tx).await?;
    tx.commit().await?;
    Ok(Json(UnreadOut { unread }))
}

// ---------------------------------------------------------------- search, News, preview

#[derive(Serialize, FromRow)]
struct HitOut {
    post_id: i64,
    topic_id: i64,
    topic_title: String,
    category_name: String,
    category_slug: String,
    author: Option<String>,
    created_at: Ts,
    /// Escaped text with <mark> around the matches.
    snippet_html: String,
}

#[derive(Serialize)]
struct SearchOut {
    results: Vec<HitOut>,
    page: i64,
    pages: i64,
    total: i64,
}

/// Python's `html.escape`, quotes included.
fn escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&#x27;")
}

/// Posts whose text matches, or a topic's first post when its title does.
/// Removed posts and drafts are never found.
async fn get_search(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, RawQuery(raw): RawQuery) -> ApiResult<Json<SearchOut>> {
    let params = query(raw);
    let mut errors = ValidationErrors::default();
    let q = match params.get("q") {
        Some(v) => pyval::string(&mut errors, &loc(&["query", "q"]), &Value::String(v.clone()), 0, Some(MAX_QUERY)),
        None => Some(String::new()),
    };
    let page = query_int(&mut errors, &params, "page", Some(1)).unwrap_or(1);
    errors.finish()?;
    let q: String = py_strip(&q.unwrap_or_default()).chars().take(MAX_QUERY).collect();
    let mut db = state.pool.acquire().await?;
    let v = viewer(&mut db, &authed.user).await?;
    if q.is_empty() {
        return Ok(Json(SearchOut { results: Vec::new(), page, pages: 1, total: 0 }));
    }
    let base = "FROM forum_post p JOIN forum_topic t ON t.id = p.topic_id JOIN forum_category c ON c.id = t.category_id \
        WHERE p.removed_at IS NULL AND t.state = 'published' AND ($2 OR c.visibility = 'members') \
          AND (p.search @@ websearch_to_tsquery('simple', $1) \
               OR (p.id = t.first_post_id AND to_tsvector('simple', t.title) @@ websearch_to_tsquery('simple', $1)))";
    let total: i64 = sqlx::query_scalar(&format!("SELECT count(*) {base}")).bind(&q).bind(v.moderator).fetch_one(&mut *db).await?;
    let options = format!("StartSel={HL_START}, StopSel={HL_STOP}, MaxWords=35, MinWords=15");
    let mut results: Vec<HitOut> = sqlx::query_as(&format!(
        "SELECT p.id AS post_id, t.id AS topic_id, t.title AS topic_title, c.name AS category_name, \
                c.slug AS category_slug, u.username AS author, p.created_at, \
                coalesce(ts_headline('simple', p.body, websearch_to_tsquery('simple', $1), $3), '') AS snippet_html \
         {} ORDER BY ts_rank(p.search, websearch_to_tsquery('simple', $1)) DESC, p.id DESC LIMIT $4 OFFSET $5",
        base.replacen("WHERE", "LEFT JOIN app_user u ON u.id = p.author_id WHERE", 1)
    ))
    .bind(&q)
    .bind(v.moderator)
    .bind(&options)
    .bind(RESULTS_PER_PAGE)
    .bind((page.max(1) - 1).saturating_mul(RESULTS_PER_PAGE))
    .fetch_all(&mut *db)
    .await?;
    for hit in &mut results {
        hit.snippet_html = escape(&hit.snippet_html).replace(HL_START, "<mark>").replace(HL_STOP, "</mark>");
    }
    Ok(Json(SearchOut { results, page, pages: pages(total, RESULTS_PER_PAGE), total }))
}

#[derive(Serialize)]
struct NewsItemOut {
    topic_id: i64,
    title: String,
    category: CategoryRef,
    author: Option<String>,
    published_at: Option<Ts>,
    excerpt_html: String,
}

#[derive(Serialize)]
struct NewsOut {
    items: Vec<NewsItemOut>,
}

/// The first paragraph (block) of a post's Markdown, rendered.
fn excerpt(body: &str) -> String {
    // Python's `\s` (str.isspace) also matches \x1c-\x1f.
    let split = Regex::new(r"\n[\s\x1c-\x1f]*\n").expect("valid");
    let stripped = py_strip(body);
    let first = split.splitn(stripped, 2).next().unwrap_or_default();
    render(&first.chars().take(EXCERPT_CHARS).collect::<String>())
}

/// The newest published topics of News categories, without the ones the
/// member dismissed. Dismissing doesn't pull older topics up.
async fn get_news(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<NewsOut>> {
    let mut db = state.pool.acquire().await?;
    let v = viewer(&mut db, &authed.user).await?;
    #[derive(FromRow)]
    struct Row {
        topic_id: i64,
        title: String,
        category_id: i64,
        category_name: String,
        category_slug: String,
        author: Option<String>,
        published_at: Option<Ts>,
        body: String,
        dismissed: bool,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT t.id AS topic_id, t.title, c.id AS category_id, c.name AS category_name, c.slug AS category_slug, \
                u.username AS author, t.published_at, p.body, \
                EXISTS (SELECT 1 FROM forum_news_dismissal d WHERE d.member_id = $1 AND d.topic_id = t.id) AS dismissed \
         FROM forum_topic t JOIN forum_category c ON c.id = t.category_id JOIN forum_post p ON p.id = t.first_post_id \
         LEFT JOIN app_user u ON u.id = t.author_id \
         WHERE c.is_news IS true AND t.state = 'published' AND ($2 OR c.visibility = 'members') \
         ORDER BY t.published_at DESC, t.id DESC LIMIT $3",
    )
    .bind(v.id)
    .bind(v.moderator)
    .bind(NEWS_COUNT)
    .fetch_all(&mut *db)
    .await?;
    let items = rows
        .into_iter()
        .filter(|r| !r.dismissed)
        .map(|r| NewsItemOut {
            topic_id: r.topic_id,
            title: r.title,
            category: CategoryRef { id: r.category_id, name: r.category_name, slug: r.category_slug },
            author: r.author,
            published_at: r.published_at,
            excerpt_html: excerpt(&r.body),
        })
        .collect();
    Ok(Json(NewsOut { items }))
}

async fn dismiss_news(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser, mut path: Path) -> ApiResult<StatusCode> {
    let topic_id = path.int("topic_id");
    path.errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let v = viewer(&mut tx, &authed.user).await?;
    let t = topic(&mut tx, &v, topic_id, false).await?;
    sqlx::query("INSERT INTO forum_news_dismissal (member_id, topic_id) VALUES ($1, $2) ON CONFLICT DO NOTHING")
        .bind(v.id)
        .bind(t.id)
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Serialize)]
struct PreviewOut {
    html: String,
}

async fn preview(_: Enabled, CurrentUser(_): CurrentUser, body: Bytes) -> ApiResult<Json<PreviewOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let text_in = pyval::model(&mut errors, &base, &value).and_then(|obj| req_string(&mut errors, &base, obj, "text", MAX_BODY));
    errors.finish()?;
    Ok(Json(PreviewOut { html: render(&text_in.unwrap_or_default()) }))
}
