//! The signed-in member's private inbox and its navigation counts (the Python
//! core's `enc0re.web.routes.inbox`).

use axum::extract::{RawQuery, State};
use axum::routing::{get, put};
use axum::{Json, Router};
use serde::Serialize;
use sqlx::FromRow;

use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{PathParams, check_range, query_int};
use crate::web::session::CurrentUser;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/inbox", get(list_notices))
        .route("/inbox/counts", get(counts))
        .route("/inbox/{notice_id}/read", put(mark_read))
}

#[derive(Serialize, FromRow)]
struct NoticeOut {
    id: i64,
    kind: String,
    title: String,
    message: String,
    created_at: Ts,
    read_at: Option<Ts>,
}

#[derive(Serialize)]
struct InboxOut {
    total: i64,
    items: Vec<NoticeOut>,
}

#[derive(Serialize)]
struct InboxCountsOut {
    unread: i64,
    pending_removals: i64,
}

const COLUMNS: &str = "id, kind, title, message, created_at, read_at";

async fn list_notices(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<InboxOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(25));

    let mut db = state.pool.acquire().await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM inbox_notice WHERE recipient_id = $1")
        .bind(authed.user.id)
        .fetch_one(&mut *db)
        .await?;
    let items = sqlx::query_as(&format!(
        "SELECT {COLUMNS} FROM inbox_notice WHERE recipient_id = $1 ORDER BY created_at DESC, id DESC OFFSET $2 LIMIT $3"
    ))
    .bind(authed.user.id)
    .bind((page - 1) * page_size)
    .bind(page_size)
    .fetch_all(&mut *db)
    .await?;
    Ok(Json(InboxOut { total, items }))
}

async fn counts(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<InboxCountsOut>> {
    let mut db = state.pool.acquire().await?;
    let unread: i64 =
        sqlx::query_scalar("SELECT count(*) FROM inbox_notice WHERE recipient_id = $1 AND read_at IS NULL")
            .bind(authed.user.id)
            .fetch_one(&mut *db)
            .await?;
    let pending_removals: i64 = if authed.user.is_staff() {
        sqlx::query_scalar("SELECT count(*) FROM suggestion_removal_request WHERE decision IS NULL")
            .fetch_one(&mut *db)
            .await?
    } else {
        0
    };
    Ok(Json(InboxCountsOut { unread, pending_removals }))
}

async fn mark_read(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    PathParams(notice_id): PathParams<i64>,
) -> ApiResult<Json<NoticeOut>> {
    let notice: Option<NoticeOut> = sqlx::query_as(&format!(
        "UPDATE inbox_notice SET read_at = coalesce(read_at, now()) WHERE id = $1 AND recipient_id = $2 RETURNING {COLUMNS}"
    ))
    .bind(notice_id)
    .bind(authed.user.id)
    .fetch_optional(&state.pool)
    .await?;
    notice.map(Json).ok_or_else(|| ApiError::new(axum::http::StatusCode::NOT_FOUND, "Notice not found."))
}
