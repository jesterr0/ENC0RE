//! Signed-in checklist routes (the Python core's
//! `enc0re.web.routes.checklists`). List permissions also apply to export and
//! sharing.

use axum::body::Bytes;
use axum::extract::{FromRequestParts, RawPathParams, State};
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, put};
use axum::{Json, Router};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection, Postgres, QueryBuilder};

use crate::checklists::{MAX_DESCRIPTION, MAX_ITEMS, MAX_NOTE, MAX_TITLE, export_tasks, one_line, parse_items};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::User;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::pyval::{self, Loc, at, json_body, loc, py_strip};
use crate::web::session::CurrentUser;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/lists", get(index).post(create))
        .route("/lists/{list_id}", get(detail).patch(update).delete(delete_list))
        .route("/lists/{list_id}/items", axum::routing::post(add_items))
        .route("/lists/{list_id}/items/{item_id}", patch(update_item).delete(delete_item))
        .route("/lists/{list_id}/export", get(export))
        .route("/lists/{list_id}/visibility", put(update_visibility))
        .route("/lists/{list_id}/members", put(share))
        .route("/lists/{list_id}/members/{user_id}", delete(unshare))
}

pub(super) const NUL_PATTERN: &str = r"^[^\x00]*$";

// ---------------------------------------------------------------- path and body checks

/// Row ids in the path (`Path(ge=1, le=2**63 - 1)`), with their errors kept
/// so a bad body is reported with them, as FastAPI does.
pub(super) struct RowIds {
    pub(super) ids: Vec<Option<i64>>,
    pub(super) errors: ValidationErrors,
}

impl<S: Send + Sync> FromRequestParts<S> for RowIds {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, ApiError> {
        let raw = RawPathParams::from_request_parts(parts, state).await.map_err(|_| ApiError::not_found())?;
        let mut errors = ValidationErrors::default();
        let mut ids = Vec::new();
        for (name, value) in raw.iter() {
            let text = value.trim();
            let id = match text.parse::<i64>() {
                Ok(id) if id < 1 => {
                    errors.push(&["path", name], "greater_than_equal", "Input should be greater than or equal to 1");
                    None
                }
                Ok(id) => Some(id),
                Err(_) if !text.is_empty() && text.trim_start_matches('+').chars().all(|c| c.is_ascii_digit()) => {
                    errors.push(&["path", name], "less_than_equal", "Input should be less than or equal to 9223372036854775807");
                    None
                }
                Err(_) => {
                    errors.push(
                        &["path", name],
                        "int_parsing",
                        "Input should be a valid integer, unable to parse string as an integer",
                    );
                    None
                }
            };
            ids.push(id);
        }
        Ok(RowIds { ids, errors })
    }
}

impl RowIds {
    /// The ids, or the 422 for the path (and any body errors added to it).
    pub(super) fn finish(self) -> ApiResult<Vec<i64>> {
        self.errors.finish()?;
        Ok(self.ids.into_iter().flatten().collect())
    }
}

/// A constrained string: stripped first when asked (pydantic-core strips as
/// Rust's `trim`), then its length, then no NUL.
pub(super) fn text(errors: &mut ValidationErrors, loc: &Loc, value: &Value, strip: bool, min: usize, max: usize) -> Option<String> {
    let Value::String(s) = value else {
        errors.push_at(loc.clone(), "string_type", "Input should be a valid string");
        return None;
    };
    let s = if strip { s.trim() } else { s.as_str() };
    let checked = pyval::string(errors, loc, &Value::String(s.to_owned()), min, Some(max))?;
    if checked.contains('\0') {
        errors.push_at(loc.clone(), "string_pattern_mismatch", format!("String should match pattern '{NUL_PATTERN}'"));
        return None;
    }
    Some(checked)
}

pub(super) fn body_object<'a>(errors: &mut ValidationErrors, value: &'a Value) -> Option<&'a serde_json::Map<String, Value>> {
    pyval::model(errors, &loc(&["body"]), value)
}

pub(super) fn visibility(errors: &mut ValidationErrors, value: &Value) -> Option<String> {
    pyval::literal(errors, &loc(&["body", "visibility"]), value, &["private", "group"])
}

// ---------------------------------------------------------------- access

#[derive(FromRow)]
pub(super) struct Visible {
    pub(super) id: i64,
    pub(super) owner_id: Option<i64>,
    pub(super) name: String,
    pub(super) description: String,
    pub(super) visibility: String,
    pub(super) updated_at: Ts,
    pub(super) owner: Option<String>,
    pub(super) can_edit: bool,
    pub(super) can_manage: bool,
}

/// The lists a member sees, with what they may do: the same rules for the
/// index and every list endpoint.
pub(super) fn visible_sql(user: &User) -> String {
    let mut manage = "c.owner_id = $1".to_owned();
    if user.is_staff() {
        manage = format!("({manage} OR c.visibility = 'group' OR o.id IS NULL OR o.role = 'member')");
    }
    let manage = format!("coalesce({manage}, false)");
    let edit = format!("({manage} OR c.visibility = 'group' OR m.can_edit IS TRUE)");
    format!(
        "SELECT c.id, c.owner_id, c.name, c.description, c.visibility, c.updated_at, o.username AS owner, \
                coalesce({edit}, false) AS can_edit, {manage} AS can_manage \
         FROM checklist c LEFT JOIN app_user o ON o.id = c.owner_id \
         LEFT JOIN checklist_member m ON m.checklist_id = c.id AND m.user_id = $1 \
         WHERE ({edit} OR m.user_id IS NOT NULL)"
    )
}

#[derive(Clone, Copy, PartialEq)]
pub(super) enum Need {
    View,
    Edit,
    Manage,
}

pub(super) async fn access(db: &mut PgConnection, user: &User, list_id: i64, need: Need) -> ApiResult<Visible> {
    // Take the parent lock before checking access: a waiting change then sees
    // permission changes that committed while it waited. Readers share it.
    let lock = if need == Need::View { "FOR SHARE" } else { "FOR UPDATE" };
    sqlx::query(&format!("SELECT id FROM checklist WHERE id = $1 {lock}")).bind(list_id).execute(&mut *db).await?;
    let row: Option<Visible> = sqlx::query_as(&format!("{} AND c.id = $2", visible_sql(user)))
        .bind(user.id)
        .bind(list_id)
        .fetch_optional(&mut *db)
        .await?;
    let Some(row) = row else { return Err(ApiError::new(StatusCode::NOT_FOUND, "Checklist not found.")) };
    if need == Need::Manage && !row.can_manage {
        return Err(ApiError::forbidden("Only the owner or authorized staff can manage this checklist."));
    }
    if need == Need::Edit && !row.can_edit {
        return Err(ApiError::forbidden("You have view-only access to this checklist."));
    }
    Ok(row)
}

pub(super) async fn touch(db: &mut PgConnection, list_id: i64) -> sqlx::Result<()> {
    sqlx::query("UPDATE checklist SET updated_at = clock_timestamp() WHERE id = $1").bind(list_id).execute(db).await?;
    Ok(())
}

// ---------------------------------------------------------------- ETags

// Open lists check for changes every few seconds. Every change to a list sets
// its updated_at, so an ETag built from it (and from what decides this
// member's view) lets an unchanged list answer 304 without reading its items.

/// Python's `datetime.timestamp()` as `str()` shows it.
fn py_timestamp(at: &Ts) -> String {
    let seconds = at.timestamp_micros() as f64 / 1e6;
    let text = format!("{seconds}");
    if text.contains('.') { text } else { format!("{text}.0") }
}

fn member_tag(user: &User) -> String {
    format!("{}.{}", user.id, user.role.as_str())
}

fn unchanged(headers: &HeaderMap, etag: &str) -> Option<Response> {
    let matches = headers.get(header::IF_NONE_MATCH).and_then(|v| v.to_str().ok()) == Some(etag);
    matches.then(|| with_etag(StatusCode::NOT_MODIFIED.into_response(), etag))
}

fn with_etag(mut response: Response, etag: &str) -> Response {
    if let Ok(value) = HeaderValue::from_str(etag) {
        response.headers_mut().insert(header::ETAG, value);
    }
    response
}

// ---------------------------------------------------------------- lists

#[derive(Serialize)]
struct ChecklistOut {
    id: i64,
    name: String,
    description: String,
    visibility: String,
    updated_at: Ts,
}

#[derive(Serialize)]
struct ChecklistCard {
    id: i64,
    name: String,
    description: String,
    visibility: String,
    updated_at: Ts,
    owner: Option<String>,
    item_count: i64,
    done_count: i64,
}

#[derive(Serialize, FromRow)]
struct ItemOut {
    id: i64,
    title: String,
    note: String,
    done: bool,
}

#[derive(Serialize, FromRow)]
struct ShareOut {
    user_id: i64,
    username: String,
    can_edit: bool,
}

#[derive(Serialize)]
struct ChecklistDetail {
    id: i64,
    name: String,
    description: String,
    visibility: String,
    updated_at: Ts,
    owner: Option<String>,
    can_edit: bool,
    can_manage: bool,
    items: Vec<ItemOut>,
    members: Vec<ShareOut>,
}

async fn index(State(state): State<AppState>, CurrentUser(authed): CurrentUser, headers: HeaderMap) -> ApiResult<Response> {
    let user = &authed.user;
    let mut db = state.pool.acquire().await?;
    let visible = visible_sql(user);
    let (count, latest): (i64, Option<Ts>) =
        sqlx::query_as(&format!("SELECT count(*), max(v.updated_at) FROM ({visible}) v"))
            .bind(user.id)
            .fetch_one(&mut *db)
            .await?;
    let stamp = latest.as_ref().map_or_else(|| "0".to_owned(), py_timestamp);
    let etag = format!("W/\"lists.{count}.{stamp}.{}\"", member_tag(user));
    if let Some(response) = unchanged(&headers, &etag) {
        return Ok(response);
    }
    #[derive(FromRow)]
    struct Row {
        #[sqlx(flatten)]
        list: Visible,
        item_count: i64,
        done_count: i64,
    }
    let rows: Vec<Row> = sqlx::query_as(&format!(
        "SELECT v.*, (SELECT count(*) FROM checklist_item i WHERE i.checklist_id = v.id) AS item_count, \
                (SELECT count(*) FROM checklist_item i WHERE i.checklist_id = v.id AND i.done) AS done_count \
         FROM ({visible}) v ORDER BY v.updated_at DESC, v.id DESC"
    ))
    .bind(user.id)
    .fetch_all(&mut *db)
    .await?;
    let cards: Vec<ChecklistCard> = rows
        .into_iter()
        .map(|r| ChecklistCard {
            id: r.list.id,
            name: r.list.name,
            description: r.list.description,
            visibility: r.list.visibility,
            updated_at: r.list.updated_at,
            owner: r.list.owner,
            item_count: r.item_count,
            done_count: r.done_count,
        })
        .collect();
    Ok(with_etag(Json(cards).into_response(), &etag))
}

async fn create(State(state): State<AppState>, CurrentUser(authed): CurrentUser, body: Bytes) -> ApiResult<(StatusCode, Json<ChecklistOut>)> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = body_object(&mut errors, &value) {
        let name = pyval::required(&mut errors, &base, obj, "name")
            .and_then(|v| text(&mut errors, &at(&base, "name"), v, true, 1, 120));
        let description = match obj.get("description") {
            Some(v) => text(&mut errors, &at(&base, "description"), v, false, 0, MAX_DESCRIPTION),
            None => Some(String::new()),
        };
        let vis = match obj.get("visibility") {
            Some(v) => visibility(&mut errors, v),
            None => Some("private".to_owned()),
        };
        if let (Some(name), Some(description), Some(vis)) = (name, description, vis) {
            parsed = Some((name, description, vis));
        }
    }
    errors.finish()?;
    let Some((name, description, vis)) = parsed else { unreachable!("a valid body is a list") };
    let (id, updated_at): (i64, Ts) = sqlx::query_as(
        "INSERT INTO checklist (owner_id, name, description, visibility) VALUES ($1, $2, $3, $4) RETURNING id, updated_at",
    )
    .bind(authed.user.id)
    .bind(one_line(&name))
    .bind(py_strip(&description))
    .bind(&vis)
    .fetch_one(&state.pool)
    .await?;
    Ok((
        StatusCode::CREATED,
        Json(ChecklistOut { id, name: one_line(&name), description: py_strip(&description).to_owned(), visibility: vis, updated_at }),
    ))
}

async fn detail(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, headers: HeaderMap) -> ApiResult<Response> {
    let [list_id] = ids.finish()?[..] else { return Err(ApiError::not_found()) };
    let user = &authed.user;
    let mut tx = state.pool.begin().await?;
    let list = access(&mut tx, user, list_id, Need::View).await?;
    let etag = format!(
        "W/\"list.{list_id}.{}.{}.{}{}\"",
        py_timestamp(&list.updated_at),
        member_tag(user),
        u8::from(list.can_edit),
        u8::from(list.can_manage)
    );
    if let Some(response) = unchanged(&headers, &etag) {
        return Ok(response);
    }
    let members = if list.can_manage {
        sqlx::query_as(
            "SELECT m.user_id, u.username, m.can_edit FROM checklist_member m JOIN app_user u ON u.id = m.user_id \
             WHERE m.checklist_id = $1 ORDER BY lower(u.username)",
        )
        .bind(list_id)
        .fetch_all(&mut *tx)
        .await?
    } else {
        Vec::new()
    };
    let items = sqlx::query_as("SELECT id, title, note, done FROM checklist_item WHERE checklist_id = $1 ORDER BY id")
        .bind(list_id)
        .fetch_all(&mut *tx)
        .await?;
    tx.commit().await?;
    let out = ChecklistDetail {
        id: list.id,
        name: list.name,
        description: list.description,
        visibility: list.visibility,
        updated_at: list.updated_at,
        owner: list.owner,
        can_edit: list.can_edit,
        can_manage: list.can_manage,
        items,
        members,
    };
    Ok(with_etag(Json(out).into_response(), &etag))
}

async fn update(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, body: Bytes) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let value = json_body(&body)?;
    let mut parsed = None;
    if let Some(obj) = body_object(&mut errors, &value) {
        let name = pyval::required(&mut errors, &base, obj, "name")
            .and_then(|v| text(&mut errors, &at(&base, "name"), v, true, 1, 120));
        let description = pyval::required(&mut errors, &base, obj, "description")
            .and_then(|v| text(&mut errors, &at(&base, "description"), v, false, 0, MAX_DESCRIPTION));
        if let (Some(name), Some(description)) = (name, description) {
            parsed = Some((name, description));
        }
    }
    let list_id = path_then_body(ids, errors)?[0];
    let Some((name, description)) = parsed else { unreachable!("a valid body is list info") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Edit).await?;
    sqlx::query("UPDATE checklist SET name = $2, description = $3, updated_at = clock_timestamp() WHERE id = $1")
        .bind(list_id)
        .bind(one_line(&name))
        .bind(py_strip(&description))
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// Path errors first, then the body's, in one 422.
pub(super) fn path_then_body(ids: RowIds, body_errors: ValidationErrors) -> ApiResult<Vec<i64>> {
    let RowIds { ids, mut errors } = ids;
    errors.extend(body_errors);
    errors.finish()?;
    Ok(ids.into_iter().flatten().collect())
}

async fn delete_list(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds) -> ApiResult<StatusCode> {
    let [list_id] = ids.finish()?[..] else { return Err(ApiError::not_found()) };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Manage).await?;
    sqlx::query("DELETE FROM checklist WHERE id = $1").bind(list_id).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- items

async fn add_items(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, body: Bytes) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let value = json_body(&body)?;
    let text_value = body_object(&mut errors, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "text").and_then(|v| text(&mut errors, &at(&base, "text"), v, false, 1, 1_000_000))
    });
    let list_id = path_then_body(ids, errors)?[0];
    let Some(text_value) = text_value else { unreachable!("a valid body has text") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Edit).await?;
    let items = parse_items(&text_value);
    let unprocessable = |m: String| ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, m);
    if items.is_empty() {
        return Err(unprocessable("Enter at least one checklist item.".into()));
    }
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM checklist_item WHERE checklist_id = $1")
        .bind(list_id)
        .fetch_one(&mut *tx)
        .await?;
    if count + items.len() as i64 > MAX_ITEMS {
        return Err(unprocessable(format!("A checklist can hold up to {MAX_ITEMS} items.")));
    }
    if items.iter().any(|i| i.title.chars().count() > MAX_TITLE || i.note.chars().count() > MAX_NOTE) {
        return Err(unprocessable(format!("Titles can have up to {MAX_TITLE} characters and notes {MAX_NOTE}.")));
    }
    for chunk in items.chunks(1000) {
        let mut insert: QueryBuilder<Postgres> = QueryBuilder::new("INSERT INTO checklist_item (checklist_id, title, note, done) ");
        insert.push_values(chunk, |mut row, item| {
            row.push_bind(list_id).push_bind(&item.title).push_bind(&item.note).push_bind(item.done);
        });
        insert.build().execute(&mut *tx).await?;
    }
    touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

pub(super) async fn find_item(db: &mut PgConnection, list_id: i64, item_id: i64) -> ApiResult<()> {
    let found: Option<i64> = sqlx::query_scalar("SELECT id FROM checklist_item WHERE id = $1 AND checklist_id = $2")
        .bind(item_id)
        .bind(list_id)
        .fetch_optional(db)
        .await?;
    found.map(|_| ()).ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "Checklist item not found."))
}

async fn update_item(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, body: Bytes) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let value = json_body(&body)?;
    let mut patch = None;
    if let Some(obj) = body_object(&mut errors, &value) {
        let optional = |errors: &mut ValidationErrors, name: &str, max: usize, min: usize| match obj.get(name) {
            None | Some(Value::Null) => Some(None),
            Some(v) => text(errors, &at(&base, name), v, true, min, max).map(Some),
        };
        let title = optional(&mut errors, "title", MAX_TITLE, 1);
        let note = optional(&mut errors, "note", MAX_NOTE, 0);
        let done = match obj.get("done") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::boolean(&mut errors, &at(&base, "done"), v).map(Some),
        };
        if let (Some(title), Some(note), Some(done)) = (title, note, done) {
            patch = Some((title, note, done));
        }
    }
    let ids = path_then_body(ids, errors)?;
    let (list_id, item_id) = (ids[0], ids[1]);
    let Some((title, note, done)) = patch else { unreachable!("a valid body is a patch") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Edit).await?;
    find_item(&mut tx, list_id, item_id).await?;
    sqlx::query(
        "UPDATE checklist_item SET title = coalesce($2, title), note = coalesce($3, note), done = coalesce($4, done) WHERE id = $1",
    )
    .bind(item_id)
    .bind(title.as_deref().map(one_line))
    .bind(note.as_deref().map(one_line))
    .bind(done)
    .execute(&mut *tx)
    .await?;
    touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn delete_item(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds) -> ApiResult<StatusCode> {
    let ids = ids.finish()?;
    let (list_id, item_id) = (ids[0], ids[1]);
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Edit).await?;
    find_item(&mut tx, list_id, item_id).await?;
    sqlx::query("DELETE FROM checklist_item WHERE id = $1").bind(item_id).execute(&mut *tx).await?;
    touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn export(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds) -> ApiResult<Response> {
    let [list_id] = ids.finish()?[..] else { return Err(ApiError::not_found()) };
    let mut tx = state.pool.begin().await?;
    let list = access(&mut tx, &authed.user, list_id, Need::View).await?;
    let items: Vec<(String, String, bool)> =
        sqlx::query_as("SELECT title, note, done FROM checklist_item WHERE checklist_id = $1 ORDER BY id")
            .bind(list_id)
            .fetch_all(&mut *tx)
            .await?;
    tx.commit().await?;
    let text = export_tasks(&list.name, &list.description, &items);
    Ok((
        [
            (header::CONTENT_TYPE, "text/plain; charset=utf-8".to_owned()),
            (header::CONTENT_DISPOSITION, format!("attachment; filename=\"checklist-{list_id}.md\"")),
        ],
        text,
    )
        .into_response())
}

// ---------------------------------------------------------------- sharing

async fn update_visibility(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, body: Bytes) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let value = json_body(&body)?;
    let vis = body_object(&mut errors, &value)
        .and_then(|obj| pyval::required(&mut errors, &base, obj, "visibility").and_then(|v| visibility(&mut errors, v)));
    let list_id = path_then_body(ids, errors)?[0];
    let Some(vis) = vis else { unreachable!("a valid body has a visibility") };
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Manage).await?;
    sqlx::query("UPDATE checklist SET visibility = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(list_id)
        .bind(&vis)
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn share(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds, body: Bytes) -> ApiResult<StatusCode> {
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let value = json_body(&body)?;
    let mut parsed = None;
    if let Some(obj) = body_object(&mut errors, &value) {
        let username = pyval::required(&mut errors, &base, obj, "username")
            .and_then(|v| text(&mut errors, &at(&base, "username"), v, true, 2, 64));
        let can_edit = match obj.get("can_edit") {
            Some(v) => pyval::boolean(&mut errors, &at(&base, "can_edit"), v),
            None => Some(false),
        };
        if let (Some(username), Some(can_edit)) = (username, can_edit) {
            parsed = Some((username, can_edit));
        }
    }
    let list_id = path_then_body(ids, errors)?[0];
    let Some((username, can_edit)) = parsed else { unreachable!("a valid body is a share") };
    let mut tx = state.pool.begin().await?;
    let list = access(&mut tx, &authed.user, list_id, Need::Manage).await?;
    let member: Option<i64> =
        sqlx::query_scalar("SELECT id FROM app_user WHERE lower(username) = $1 AND is_active FOR KEY SHARE")
            .bind(username.to_lowercase())
            .fetch_optional(&mut *tx)
            .await?;
    let Some(member) = member else { return Err(ApiError::new(StatusCode::NOT_FOUND, "Active member not found.")) };
    if Some(member) == list.owner_id {
        return Err(ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, "The owner already has access."));
    }
    sqlx::query(
        "INSERT INTO checklist_member (checklist_id, user_id, can_edit) VALUES ($1, $2, $3) \
         ON CONFLICT (checklist_id, user_id) DO UPDATE SET can_edit = excluded.can_edit",
    )
    .bind(list_id)
    .bind(member)
    .bind(can_edit)
    .execute(&mut *tx)
    .await?;
    touch(&mut tx, list_id).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn unshare(State(state): State<AppState>, CurrentUser(authed): CurrentUser, ids: RowIds) -> ApiResult<StatusCode> {
    let ids = ids.finish()?;
    let (list_id, user_id) = (ids[0], ids[1]);
    let mut tx = state.pool.begin().await?;
    access(&mut tx, &authed.user, list_id, Need::Manage).await?;
    let removed = sqlx::query("DELETE FROM checklist_member WHERE checklist_id = $1 AND user_id = $2")
        .bind(list_id)
        .bind(user_id)
        .execute(&mut *tx)
        .await?
        .rows_affected();
    if removed > 0 {
        touch(&mut tx, list_id).await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
