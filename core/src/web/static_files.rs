//! Files: uploaded media, the bundled user guide, and the built frontend with
//! an SPA fallback to index.html.

use std::path::{Component, Path, PathBuf};

use axum::body::Body;
use axum::extract::{Path as UrlPath, Request, State};
use axum::http::header::{self, HeaderValue};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Redirect, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde_json::json;
use tower::ServiceExt;
use tower_http::services::ServeFile;

use super::session::{two_factor_setup_required, MaybeSession};
use super::AppState;
use crate::config::DocsAccess;

const IMMUTABLE: &str = "public, max-age=31536000, immutable";

/// Content types of the files /media/ serves, by extension.
pub fn media_content_type(ext: &str) -> Option<&'static str> {
    Some(match ext {
        "png" => "image/png",
        "jpg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "ico" => "image/x-icon",
        "svg" => "image/svg+xml",
        "woff2" => "font/woff2",
        "woff" => "font/woff",
        _ => return None,
    })
}

/// Only generated names are served:
/// `(logo|favicon|background|asset|avatar)-<16 hex>.<known extension>`.
pub fn media_name_ok(name: &str) -> bool {
    let Some((stem, ext)) = name.rsplit_once('.') else {
        return false;
    };
    let Some((kind, hash)) = stem.split_once('-') else {
        return false;
    };
    matches!(kind, "logo" | "favicon" | "background" | "asset" | "avatar")
        && hash.len() == 16
        && hash.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
        && media_content_type(ext).is_some()
}

pub fn media_routes() -> Router<AppState> {
    Router::new().route("/media/{name}", get(media))
}

async fn media(
    State(state): State<AppState>,
    UrlPath(name): UrlPath<String>,
    request: Request,
) -> Response {
    let path = state.config.media_dir.join(&name);
    if !media_name_ok(&name) || !path.is_file() {
        return (StatusCode::NOT_FOUND, Json(json!({"detail": "Not Found"}))).into_response();
    }
    let ext = name.rsplit_once('.').map(|(_, e)| e).unwrap_or_default();
    let mut response = serve_file(&path, request).await;
    let headers = response.headers_mut();
    if let Some(ct) = media_content_type(ext) {
        headers.insert(header::CONTENT_TYPE, HeaderValue::from_static(ct));
    }
    // Names are content hashes, so a file never changes.
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static(IMMUTABLE));
    headers.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    // Opened directly, an image (even an SVG) gets no script and no origin.
    headers.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static("default-src 'none'; style-src 'unsafe-inline'; sandbox"),
    );
    response
}

/// The built frontend; unknown paths get index.html so the SPA can route them.
pub async fn frontend(State(state): State<AppState>, request: Request) -> Response {
    let path = request.uri().path().trim_start_matches('/').to_owned();
    if path.starts_with("api/") {
        return (StatusCode::NOT_FOUND, Json(json!({"detail": "Not Found"}))).into_response();
    }
    let Some(root) = state.config.frontend_dir.as_deref() else {
        return (StatusCode::NOT_FOUND, Json(json!({"detail": "Not Found"}))).into_response();
    };
    let index = root.join("index.html");
    if !index.is_file() {
        return (StatusCode::NOT_FOUND, Json(json!({"detail": "Not Found"}))).into_response();
    }
    let (file, cache) = match safe_join(root, &path).filter(|p| !path.is_empty() && p.is_file() && contained(root, p)) {
        // Hashed build assets never change; everything else must revalidate.
        Some(file) if path.contains("_app/immutable/") => (file, IMMUTABLE),
        Some(file) => (file, "no-cache"),
        None => (index, "no-cache"),
    };
    let mut response = serve_file(&file, request).await;
    response.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static(cache));
    response
}

/// The guide's routes at ENC0RE_DOCS_PATH, when configured and built.
pub fn docs_routes(state: &AppState) -> Option<Router<AppState>> {
    let prefix = state.config.docs_path.clone()?;
    let root = &state.config.docs_dir;
    if !root.join("index.html").is_file() {
        tracing::warn!(
            "ENC0RE_DOCS_PATH is {prefix} but {} holds no built guide; not serving it",
            root.display()
        );
        return None;
    }
    let home = format!("{prefix}/");
    Some(
        Router::new()
            .route(&prefix, get(move || async move { Redirect::permanent(&home) }))
            .route(&format!("{prefix}/"), get(docs_home))
            .route(&format!("{prefix}/{{*path}}"), get(docs_page)),
    )
}

async fn docs_home(
    State(state): State<AppState>,
    session: MaybeSession,
    request: Request,
) -> Response {
    docs_file(state, session, String::new(), request).await
}

async fn docs_page(
    State(state): State<AppState>,
    session: MaybeSession,
    UrlPath(path): UrlPath<String>,
    request: Request,
) -> Response {
    docs_file(state, session, path, request).await
}

async fn docs_file(
    state: AppState,
    MaybeSession(session): MaybeSession,
    path: String,
    request: Request,
) -> Response {
    let config = &state.config;
    let prefix = config.docs_path.as_deref().unwrap_or("");
    let members_only = config.docs_access == DocsAccess::Members;
    if members_only {
        let Some(authed) = session else {
            let uri = request.uri();
            let here = uri.path_and_query().map(|p| p.as_str()).unwrap_or(uri.path());
            return Redirect::to(&format!("/login?next={}", percent_encode(here))).into_response();
        };
        match two_factor_setup_required(&state.pool, &authed.user).await {
            // The app's home page asks them to turn two-factor on first.
            Ok(true) => return Redirect::to("/").into_response(),
            Ok(false) => {}
            Err(err) => return crate::error::ApiError::from(err).into_response(),
        }
    }
    // Members-only pages must not be kept by a shared cache (a proxy or CDN).
    let cache = if members_only { "private, no-cache" } else { "no-cache" };
    let root = &config.docs_dir;
    if let Some(mut candidate) = safe_join(root, &path) {
        if candidate.is_dir() {
            // Pages link relative to their own folder, so it must end in "/".
            if !path.is_empty() && !path.ends_with('/') {
                return Redirect::permanent(&format!("{prefix}/{path}/")).into_response();
            }
            candidate = candidate.join("index.html");
        }
        if candidate.is_file() && contained(root, &candidate) {
            let cache = if hashed_asset(&path) {
                if members_only {
                    "private, max-age=31536000, immutable".to_owned()
                } else {
                    IMMUTABLE.to_owned()
                }
            } else {
                cache.to_owned()
            };
            let mut response = serve_file(&candidate, request).await;
            if let Ok(value) = HeaderValue::from_str(&cache) {
                response.headers_mut().insert(header::CACHE_CONTROL, value);
            }
            return response;
        }
    }
    (StatusCode::NOT_FOUND, "Not Found").into_response()
}

/// The theme's own files carry a content hash: `assets/…​.<8 hex>.min.(css|js)`.
fn hashed_asset(path: &str) -> bool {
    let Some(rest) = path.strip_prefix("assets/") else {
        return false;
    };
    let Some(stem) = rest.strip_suffix(".min.css").or_else(|| rest.strip_suffix(".min.js")) else {
        return false;
    };
    let Some((name, hash)) = stem.rsplit_once('.') else {
        return false;
    };
    !name.is_empty() && hash.len() == 8 && hash.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
}

/// `root/path` when the path stays inside root (no `..`, no absolute parts).
fn safe_join(root: &Path, path: &str) -> Option<PathBuf> {
    let mut out = root.to_path_buf();
    for component in Path::new(path).components() {
        match component {
            Component::Normal(part) => out.push(part),
            Component::CurDir => {}
            _ => return None,
        }
    }
    Some(out)
}

/// Whether `file`, symlinks resolved, is still inside `root`: a link in the
/// folder must not serve a file from elsewhere (Starlette's StaticFiles
/// refuses those too).
fn contained(root: &Path, file: &Path) -> bool {
    match (root.canonicalize(), file.canonicalize()) {
        (Ok(root), Ok(file)) => file.starts_with(root),
        _ => false,
    }
}

async fn serve_file(path: &Path, request: Request) -> Response {
    match ServeFile::new(path).oneshot(request).await {
        Ok(response) => response.map(Body::new),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

/// `urllib.parse.quote(s, safe='')`.
fn percent_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"_.-~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn media_names() {
        assert!(media_name_ok("logo-0123456789abcdef.png"));
        assert!(media_name_ok("asset-0123456789abcdef.woff2"));
        assert!(!media_name_ok("logo-0123456789ABCDEF.png"));
        assert!(!media_name_ok("logo-0123456789abcde.png"));
        assert!(!media_name_ok("other-0123456789abcdef.png"));
        assert!(!media_name_ok("logo-0123456789abcdef.exe"));
        assert!(!media_name_ok("../logo-0123456789abcdef.png"));
    }

    #[test]
    fn joins_stay_inside_root() {
        let root = Path::new("/srv/app");
        assert_eq!(safe_join(root, "a/b.js"), Some(PathBuf::from("/srv/app/a/b.js")));
        assert_eq!(safe_join(root, "../etc/passwd"), None);
        assert_eq!(safe_join(root, "/etc/passwd"), None);
        assert_eq!(safe_join(root, ""), Some(PathBuf::from("/srv/app")));
    }

    #[test]
    fn hashed_assets() {
        assert!(hashed_asset("assets/stylesheets/main.66234c7e.min.css"));
        assert!(hashed_asset("assets/javascripts/bundle.0123abcd.min.js"));
        assert!(!hashed_asset("assets/main.min.css"));
        assert!(!hashed_asset("index.html"));
    }

    #[test]
    fn quoting() {
        assert_eq!(percent_encode("/docs/a b?x=1"), "%2Fdocs%2Fa%20b%3Fx%3D1");
    }
}
