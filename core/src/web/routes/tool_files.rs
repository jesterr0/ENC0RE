//! Files of the Tools module's releases: a manager uploads them to a tool, a
//! release takes them (`file_ids`, in `tools`), and members download them. The
//! read API serves the same files to a member's own programs, and the plugins
//! among them as a plugin repository.

use std::collections::HashMap;
use std::io::Write;
use std::path::PathBuf;

use axum::extract::{RawQuery, Request, State};
use axum::http::header::{CACHE_CONTROL, CONTENT_DISPOSITION, CONTENT_TYPE, HeaderValue, X_CONTENT_TYPE_OPTIONS};
use axum::http::StatusCode;
use axum::response::Response;
use axum::routing::{get, post};
use axum::{Json, Router};
use http_body_util::BodyExt;
use serde::Serialize;
use sha2::{Digest, Sha256};
use sqlx::PgConnection;
use uuid::Uuid;

use super::contribution::PathId;
use super::tools::{Enabled, error, invalid, tool};
use crate::error::{ApiError, ApiResult};
use crate::tool_files::{self, MAX_FILE_BYTES, MAX_FILE_NAME, MAX_FILES, Plugin, ToolFile, percent_encode};
use crate::web::AppState;
use crate::web::pyval::py_strip;
use crate::web::session::{CurrentUser, Manager};
use crate::web::static_files::serve_file;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/tools/{tool_id}/files", post(upload))
        .route("/tools/files/{file_id}", get(download).delete(discard))
}

#[derive(Serialize)]
pub(super) struct FileOut {
    id: i64,
    name: String,
    size: i64,
    sha256: String,
    plugin: Option<Plugin>,
}

impl From<ToolFile> for FileOut {
    fn from(f: ToolFile) -> Self {
        let plugin = f.plugin();
        Self { id: f.id, name: f.name, size: f.size, sha256: f.sha256, plugin }
    }
}

/// A half-written upload, removed again unless it was moved to its place.
struct Temporary(PathBuf);

impl Drop for Temporary {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

fn file_name(raw: Option<String>) -> ApiResult<String> {
    let query: HashMap<String, String> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let name = py_strip(query.get("name").map_or("", String::as_str)).to_owned();
    if name.is_empty() || name.starts_with('.') || name.contains(['/', '\\']) || name.chars().any(char::is_control) {
        return Err(invalid("Give the file a name, without folders."));
    }
    if name.chars().count() > MAX_FILE_NAME {
        return Err(invalid(format!("A file's name is at most {MAX_FILE_NAME} characters.")));
    }
    Ok(name)
}

fn io_error(e: std::io::Error) -> ApiError {
    anyhow::Error::from(e).context("tool file").into()
}

/// The request's body is the file. It belongs to no release yet.
async fn upload(
    _: Enabled,
    State(state): State<AppState>,
    Manager(_): Manager,
    PathId(id, errors): PathId,
    RawQuery(raw): RawQuery,
    request: Request,
) -> ApiResult<(StatusCode, Json<FileOut>)> {
    errors.finish()?;
    let name = file_name(raw)?;
    let mut db = state.pool.acquire().await?;
    let tool_id = tool(&mut db, id.unwrap_or_default()).await?.id;
    drop(db);

    let media = &state.config.media_dir;
    let temporary = Temporary(tool_files::folder(media).map_err(io_error)?.join(format!("{}.tmp", Uuid::new_v4())));
    let mut sink = std::fs::File::create(&temporary.0).map_err(io_error)?;
    let mut digest = Sha256::new();
    let mut size = 0;
    let mut body = request.into_body();
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| ApiError::bad_request("The upload broke off."))?;
        let Ok(chunk) = frame.into_data() else { continue };
        size += chunk.len();
        if size > MAX_FILE_BYTES {
            let limit = MAX_FILE_BYTES / 1024 / 1024;
            return Err(error(StatusCode::PAYLOAD_TOO_LARGE, "too_large", format!("A file is at most {limit} MB.")));
        }
        digest.update(&chunk);
        sink.write_all(&chunk).map_err(io_error)?;
    }
    if size == 0 {
        return Err(invalid("The file is empty."));
    }
    sink.sync_all().map_err(io_error)?;
    drop(sink);

    let (path, named) = (temporary.0.clone(), name.clone());
    let plugin = tokio::task::spawn_blocking(move || tool_files::inspect(&path, &named))
        .await
        .map_err(anyhow::Error::from)?
        .map_err(|problem| invalid(format!("{name}: {problem}")))?;

    let mut tx = state.pool.begin().await?;
    let sha256 = hex::encode(digest.finalize());
    let upload = tool_files::Upload { path: &temporary.0, tool_id, name: &name, size: size as i64, sha256: &sha256 };
    let file = tool_files::add(&mut tx, media, upload, plugin.as_ref()).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(file.into())))
}

/// Take back an upload no release has. A release's own go with an edit of it.
async fn discard(
    _: Enabled,
    State(state): State<AppState>,
    Manager(_): Manager,
    PathId(id, errors): PathId,
) -> ApiResult<StatusCode> {
    errors.finish()?;
    let gone = sqlx::query("DELETE FROM tool_file WHERE id = $1 AND release_id IS NULL")
        .bind(id.unwrap_or_default())
        .execute(&state.pool)
        .await?
        .rows_affected();
    if gone == 0 {
        return Err(no_file());
    }
    tool_files::sweep(&state.pool, &state.config.media_dir).await;
    Ok(StatusCode::NO_CONTENT)
}

fn no_file() -> ApiError {
    error(StatusCode::NOT_FOUND, "not_found", "No such file.")
}

async fn download(
    _: Enabled,
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    PathId(id, errors): PathId,
    request: Request,
) -> ApiResult<Response> {
    errors.finish()?;
    send(&state, id.unwrap_or_default(), request).await
}

/// A published file, to whoever the caller has let in.
pub(super) async fn send(state: &AppState, file_id: i64, request: Request) -> ApiResult<Response> {
    let file: Option<ToolFile> = sqlx::query_as(&format!(
        "SELECT {} FROM tool_file WHERE id = $1 AND release_id IS NOT NULL",
        tool_files::COLUMNS
    ))
    .bind(file_id)
    .fetch_optional(&state.pool)
    .await?;
    let file = file.ok_or_else(no_file)?;
    let path = tool_files::stored(&state.config.media_dir, &file.sha256);
    if !path.is_file() {
        tracing::error!("tool file {} ({}) is missing from the media folder", file.id, file.name);
        return Err(no_file());
    }
    let mut response = serve_file(&path, request).await;
    let headers = response.headers_mut();
    // Never shown by the browser, whatever it holds, and never kept by a proxy.
    headers.insert(CONTENT_TYPE, HeaderValue::from_static("application/octet-stream"));
    headers.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    headers.insert(CACHE_CONTROL, HeaderValue::from_static("private, no-store"));
    if let Ok(value) = HeaderValue::from_str(&format!("attachment; filename*=UTF-8''{}", percent_encode(&file.name))) {
        headers.insert(CONTENT_DISPOSITION, value);
    }
    Ok(response)
}

/// Give a release exactly these files; None leaves them as they are. The
/// caller holds the tool's lock.
pub(super) async fn set_files(
    db: &mut PgConnection,
    tool_id: i64,
    release_id: i64,
    version: &str,
    file_ids: Option<&[i64]>,
) -> ApiResult<()> {
    if let Some(ids) = file_ids {
        let mine: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM tool_file WHERE id = ANY($1) AND tool_id = $2 AND (release_id IS NULL OR release_id = $3)",
        )
        .bind(ids)
        .bind(tool_id)
        .bind(release_id)
        .fetch_one(&mut *db)
        .await?;
        if mine != ids.len() as i64 {
            return Err(error(StatusCode::CONFLICT, "file_gone", "One of the files is gone. Upload it again."));
        }
        sqlx::query("DELETE FROM tool_file WHERE release_id = $1 AND NOT id = ANY($2)")
            .bind(release_id)
            .bind(ids)
            .execute(&mut *db)
            .await?;
        sqlx::query("UPDATE tool_file SET release_id = $1 WHERE id = ANY($2)")
            .bind(release_id)
            .bind(ids)
            .execute(&mut *db)
            .await?;
    }
    let files = tool_files::of_releases(db, &[release_id]).await?.remove(&release_id).unwrap_or_default();
    match tool_files::problem(db, tool_id, version, &files).await? {
        Some(problem) => Err(invalid(problem)),
        None => Ok(()),
    }
}

/// `file_ids` as sent: distinct, at most MAX_FILES.
pub(super) fn checked_ids(mut ids: Vec<i64>) -> ApiResult<Vec<i64>> {
    ids.sort_unstable();
    ids.dedup();
    if ids.len() > MAX_FILES {
        return Err(invalid(format!("A release has at most {MAX_FILES} files.")));
    }
    Ok(ids)
}
