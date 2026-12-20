//! Member requests and staff decisions about group-wide suggestion removal
//! (the Python core's `enc0re.web.routes.suggestion_removals`).

use axum::body::Bytes;
use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::{get, put};
use axum::{Json, Router};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::inbox::send_notice;
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{PathParams, check_range, query_int};
use crate::web::pyval::{self, at, json_body, loc};
use crate::web::session::{CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/suggestions/removals", get(list_removals).post(request_removal))
        .route("/suggestions/removals/{request_id}/decision", put(decide))
        .route("/suggestions/removals/{request_id}/restore", put(restore))
}

#[derive(Serialize, FromRow)]
struct RemovalOut {
    id: i64,
    tmdb_id: i64,
    title: String,
    reason: String,
    requested_by: Option<String>,
    created_at: Ts,
    reviewed_at: Option<Ts>,
}

#[derive(Serialize)]
struct RemovalPage {
    total: i64,
    items: Vec<RemovalOut>,
}

async fn request_removal(State(state): State<AppState>, CurrentUser(authed): CurrentUser, body: Bytes) -> ApiResult<StatusCode> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let tmdb_id = pyval::required(&mut errors, &base, obj, "tmdb_id")
            .and_then(|v| pyval::int(&mut errors, &at(&base, "tmdb_id"), v, Some(1), Some(i64::MAX)));
        // Stripped before the length checks, by pydantic-core (Rust's `trim`,
        // not Python's `str.strip`).
        let reason = pyval::required(&mut errors, &base, obj, "reason").and_then(|v| {
            let stripped = v.as_str().map(|s| Value::String(s.trim().to_owned()));
            pyval::string(&mut errors, &at(&base, "reason"), stripped.as_ref().unwrap_or(v), 1, Some(500))
        });
        if let (Some(tmdb_id), Some(reason)) = (tmdb_id, reason) {
            parsed = Some((tmdb_id, reason));
        }
    }
    errors.finish()?;
    let Some((tmdb_id, reason)) = parsed else { unreachable!("a valid body is a request") };

    let mut db = state.pool.acquire().await?;
    let movie: Option<Option<String>> =
        sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = 'movie' AND tmdb_id = $1")
            .bind(tmdb_id)
            .fetch_optional(&mut *db)
            .await?;
    let Some(title) = movie else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Movie not found."));
    };
    let request_id: Option<i64> = sqlx::query_scalar(
        "INSERT INTO suggestion_removal_request (tmdb_id, title, reason, requested_by_id) VALUES ($1, $2, $3, $4) \
         ON CONFLICT DO NOTHING RETURNING id",
    )
    .bind(tmdb_id)
    .bind(title.unwrap_or_else(|| format!("TMDb {tmdb_id}")))
    .bind(&reason)
    .bind(authed.user.id)
    .fetch_optional(&mut *db)
    .await?;
    if request_id.is_none() {
        return Err(ApiError::new(
            StatusCode::CONFLICT,
            "This movie is already awaiting review or has been removed from Suggestions.",
        ));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn list_removals(State(state): State<AppState>, Manager(_): Manager, RawQuery(raw): RawQuery) -> ApiResult<Json<RemovalPage>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let view = match one("view") {
        Some(v) => pyval::literal(&mut errors, &loc(&["query", "view"]), &Value::String(v), &["pending", "removed"]),
        None => Some("pending".to_owned()),
    };
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(25));
    let (filters, order) = if view.as_deref() == Some("pending") {
        ("m.decision IS NULL", "m.created_at, m.id")
    } else {
        ("m.decision = 'approved' AND m.restored_at IS NULL", "m.reviewed_at DESC, m.id DESC")
    };
    let mut db = state.pool.acquire().await?;
    let total: i64 = sqlx::query_scalar(&format!("SELECT count(*) FROM suggestion_removal_request m WHERE {filters}"))
        .fetch_one(&mut *db)
        .await?;
    let items = sqlx::query_as(&format!(
        "SELECT m.id, m.tmdb_id, m.title, m.reason, u.username AS requested_by, m.created_at, m.reviewed_at \
         FROM suggestion_removal_request m LEFT JOIN app_user u ON u.id = m.requested_by_id \
         WHERE {filters} ORDER BY {order} OFFSET $1 LIMIT $2"
    ))
    .bind((page - 1) * page_size)
    .bind(page_size)
    .fetch_all(&mut *db)
    .await?;
    Ok(Json(RemovalPage { total, items }))
}

async fn decide(
    State(state): State<AppState>,
    Manager(staff): Manager,
    PathParams(request_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<StatusCode> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let decision = pyval::model(&mut errors, &base, &value).and_then(|obj| {
        pyval::required(&mut errors, &base, obj, "decision")
            .and_then(|v| pyval::literal(&mut errors, &at(&base, "decision"), v, &["approved", "dismissed"]))
    });
    errors.finish()?;
    let Some(decision) = decision else { unreachable!("a valid body has a decision") };

    let mut tx = state.pool.begin().await?;
    let removal: Option<(Option<i64>, String)> = sqlx::query_as(
        "UPDATE suggestion_removal_request SET decision = $2, reviewed_at = now(), reviewed_by_id = $3 \
         WHERE id = $1 AND decision IS NULL RETURNING requested_by_id, title",
    )
    .bind(request_id)
    .bind(&decision)
    .bind(staff.user.id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some((requested_by, title)) = removal else {
        return Err(ApiError::new(StatusCode::CONFLICT, "This request is no longer pending."));
    };
    if let Some(member) = requested_by {
        let message = if decision == "approved" {
            format!("{title} was removed from Suggestions for the group.")
        } else {
            format!("Staff dismissed your request to remove {title} from Suggestions.")
        };
        send_notice(
            &mut tx,
            member,
            "suggestions.removal_decision",
            &format!("Suggestion removal request {decision}"),
            &message,
        )
        .await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn restore(State(state): State<AppState>, Manager(staff): Manager, PathParams(request_id): PathParams<i64>) -> ApiResult<StatusCode> {
    let restored: Option<i64> = sqlx::query_scalar(
        "UPDATE suggestion_removal_request SET restored_at = now(), restored_by_id = $2 \
         WHERE id = $1 AND decision = 'approved' AND restored_at IS NULL RETURNING id",
    )
    .bind(request_id)
    .bind(staff.user.id)
    .fetch_optional(&state.pool)
    .await?;
    if restored.is_none() {
        return Err(ApiError::new(StatusCode::CONFLICT, "This movie is no longer removed."));
    }
    Ok(StatusCode::NO_CONTENT)
}
