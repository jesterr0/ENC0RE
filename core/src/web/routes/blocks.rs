//! Blocked titles: managers block new claims on a title or one season (the
//! Python core's `enc0re.web.routes.blocks`, docs/scope/blocked-titles.md).
//! Everyone sees blocks on the title page, through the title history.

use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::{delete, get};
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::{Map, json};
use sqlx::{FromRow, PgConnection};

use crate::activity::{self, title_target};
use crate::claiming::MAX_SEASON;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::time::Ts;
use crate::web::AppState;
use crate::web::extract::{Body, PathParams, check_range, query_int};
use crate::web::session::Manager;

pub fn router() -> Router<AppState> {
    Router::new().route("/blocks", get(get_blocks).put(put_block)).route("/blocks/{block_id}", delete(delete_block))
}

const MAX_REASON: usize = 500;

#[derive(Serialize, FromRow)]
struct BlockOut {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    reason: String,
    blocked_at: Ts,
    updated_at: Ts,
}

const COLUMNS: &str = "b.id, b.media_type, b.tmdb_id, b.season_number, b.reason, b.blocked_at, b.updated_at";

#[derive(Serialize, FromRow)]
struct BlockRowOut {
    #[serde(flatten)]
    #[sqlx(flatten)]
    block: BlockOut,
    title: Option<String>,
    blocked_by: Option<String>,
    active_claims: i64,
}

#[derive(Serialize)]
struct BlockPageOut {
    total: i64,
    page: i64,
    page_size: i64,
    items: Vec<BlockRowOut>,
}

/// Active claims a block covers: the whole title, or its season.
const ACTIVE_CLAIMS: &str = "(SELECT count(*) FROM claim c WHERE c.state = 'active' AND c.media_type = b.media_type \
     AND c.tmdb_id = b.tmdb_id AND (b.season_number IS NULL OR c.season_number = b.season_number))";

/// Newest first, with the title, who blocked it and its active claims.
async fn get_blocks(State(state): State<AppState>, Manager(_): Manager, RawQuery(raw): RawQuery) -> ApiResult<Json<BlockPageOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let mut errors = ValidationErrors::default();
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(50));
    let mut db = state.pool.acquire().await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM title_block").fetch_one(&mut *db).await?;
    let items = sqlx::query_as(&format!(
        "SELECT {COLUMNS}, t.title, u.username AS blocked_by, {ACTIVE_CLAIMS} AS active_claims \
         FROM title_block b LEFT JOIN catalog_title t ON t.media_type = b.media_type AND t.tmdb_id = b.tmdb_id \
         LEFT JOIN app_user u ON u.id = b.blocked_by \
         ORDER BY b.blocked_at DESC, b.id DESC LIMIT $1 OFFSET $2"
    ))
    .bind(page_size)
    .bind((page - 1) * page_size)
    .fetch_all(&mut *db)
    .await?;
    Ok(Json(BlockPageOut { total, page, page_size, items }))
}

#[derive(Deserialize)]
struct BlockIn {
    media_type: String,
    tmdb_id: i64,
    #[serde(default)]
    season_number: Option<i64>,
    /// Checked again after trimming (MAX_REASON).
    reason: String,
}

#[derive(Serialize)]
struct BlockSetOut {
    block: BlockOut,
    /// Active claims the block covers; they stay (decision 2).
    active_claims: i64,
}

async fn active_claims(db: &mut PgConnection, block_id: i64) -> sqlx::Result<i64> {
    sqlx::query_scalar(&format!("SELECT {ACTIVE_CLAIMS} FROM title_block b WHERE b.id = $1"))
        .bind(block_id)
        .fetch_one(db)
        .await
}

fn refuse(status: u16, message: impl Into<String>) -> ApiError {
    ApiError::new(StatusCode::from_u16(status).unwrap_or(StatusCode::UNPROCESSABLE_ENTITY), message)
}

/// Block a title or season, or change the reason of its block.
async fn put_block(State(state): State<AppState>, Manager(authed): Manager, Body(body): Body<BlockIn>) -> ApiResult<Json<BlockSetOut>> {
    let mut errors = ValidationErrors::default();
    if body.media_type != "movie" && body.media_type != "tv" {
        errors.push(&["body", "media_type"], "literal_error", "Input should be 'movie' or 'tv'");
    }
    if body.tmdb_id < 1 {
        errors.push(&["body", "tmdb_id"], "greater_than_equal", "Input should be greater than or equal to 1");
    }
    match body.season_number {
        Some(n) if n < 0 => {
            errors.push(&["body", "season_number"], "greater_than_equal", "Input should be greater than or equal to 0")
        }
        Some(n) if n > MAX_SEASON as i64 => errors.push(
            &["body", "season_number"],
            "less_than_equal",
            format!("Input should be less than or equal to {MAX_SEASON}"),
        ),
        _ => {}
    }
    if body.reason.chars().count() > 2000 {
        errors.push(&["body", "reason"], "string_too_long", "String should have at most 2000 characters");
    }
    errors.finish()?;
    let season = body.season_number.map(|n| n as i32);
    let mut tx = state.pool.begin().await?;
    let old_reason: Option<String> = sqlx::query_scalar(
        "SELECT reason FROM title_block WHERE media_type = $1 AND tmdb_id = $2 AND coalesce(season_number, -1) = $3",
    )
    .bind(&body.media_type)
    .bind(body.tmdb_id)
    .bind(season.unwrap_or(-1))
    .fetch_optional(&mut *tx)
    .await?;
    if season.is_some() && body.media_type == "movie" {
        return Err(refuse(422, "Movies have no season."));
    }
    let reason = body.reason.trim().to_owned();
    if reason.is_empty() {
        return Err(refuse(422, "Give a reason."));
    }
    if reason.chars().count() > MAX_REASON {
        return Err(refuse(422, format!("Keep the reason under {MAX_REASON} characters.")));
    }
    let known: Option<i64> = sqlx::query_scalar("SELECT tmdb_id FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
        .bind(&body.media_type)
        .bind(body.tmdb_id)
        .fetch_optional(&mut *tx)
        .await?;
    if known.is_none() {
        return Err(refuse(404, "That title is not in the catalog."));
    }
    let block: BlockOut = sqlx::query_as(&format!(
        "INSERT INTO title_block AS b (media_type, tmdb_id, season_number, reason, blocked_by) \
         VALUES ($1, $2, $3, $4, $5) \
         ON CONFLICT (media_type, tmdb_id, coalesce(season_number, -1)) \
         DO UPDATE SET reason = excluded.reason, updated_at = now() RETURNING {COLUMNS}"
    ))
    .bind(&body.media_type)
    .bind(body.tmdb_id)
    .bind(season)
    .bind(&reason)
    .bind(authed.user.id)
    .fetch_one(&mut *tx)
    .await?;
    let target = title_target(&mut tx, &block.media_type, block.tmdb_id, block.season_number).await?;
    match old_reason {
        None => {
            let details = Map::from_iter([("reason".to_owned(), json!(block.reason))]);
            activity::record(&mut tx, Some(&authed.user), "block.set", target, details).await?;
        }
        Some(old) if old != block.reason => {
            let details = Map::from_iter([("changes".to_owned(), json!({"reason": [old, block.reason]}))]);
            activity::record(&mut tx, Some(&authed.user), "block.edited", target, details).await?;
        }
        Some(_) => {}
    }
    let count = active_claims(&mut tx, block.id).await?;
    tx.commit().await?;
    Ok(Json(BlockSetOut { block, active_claims: count }))
}

async fn delete_block(
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathParams(block_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    let block: Option<BlockOut> = sqlx::query_as(&format!("SELECT {COLUMNS} FROM title_block b WHERE b.id = $1 FOR UPDATE"))
        .bind(block_id)
        .fetch_optional(&mut *tx)
        .await?;
    let Some(block) = block else {
        return Err(refuse(404, "No such block."));
    };
    let target = title_target(&mut tx, &block.media_type, block.tmdb_id, block.season_number).await?;
    let details = Map::from_iter([("reason".to_owned(), json!(block.reason))]);
    activity::record(&mut tx, Some(&authed.user), "block.removed", target, details).await?;
    sqlx::query("DELETE FROM title_block WHERE id = $1").bind(block.id).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
