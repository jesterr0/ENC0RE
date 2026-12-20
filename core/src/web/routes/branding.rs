//! Branding: public read, admin edits, image upload as a raw request body (the
//! Python core's `enc0re.web.routes.branding` and `enc0re.branding`).

use axum::body::{Body as RawBody, Bytes};
use axum::extract::State;
use axum::http::StatusCode;
use axum::http::header::{CACHE_CONTROL, LOCATION};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use http_body_util::BodyExt;
use serde::Serialize;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::branding::{ImageRejected, media_dir, sniff, store_file};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::settings;
use crate::theming::{PublicView, public_view};
use crate::web::AppState;
use crate::web::extract::FullPath;
use crate::web::pyval::{self, Loc, at, json_body, literal, loc, model};
use crate::web::session::Admin;
use crate::web::static_files::media_name_ok;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/branding", get(get_branding).patch(update_branding))
        // GET only answers for the favicon; PUT and DELETE take any kind.
        .route("/branding/{kind}", get(get_favicon).put(upload_image).delete(delete_image))
}

/// The design tokens in frontend/src/app.css; each has a light and a dark value.
pub const TOKENS: &[&str] = &[
    "bg", "surface", "raised", "row", "input", "text", "muted", "subtle", "border", "accent", "accent-text", "button",
    "button-text", "danger",
];
const HEX: &str = "^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$";
const KINDS: &[&str] = &["logo", "favicon", "background"];

pub(crate) fn max_bytes(kind: &str) -> usize {
    match kind {
        "logo" => 512 * 1024,
        "favicon" => 128 * 1024,
        _ => 4 * 1024 * 1024,
    }
}

fn is_hex_color(s: &str) -> bool {
    let Some(digits) = s.strip_prefix('#') else { return false };
    (digits.len() == 3 || digits.len() == 6) && digits.bytes().all(|b| b.is_ascii_hexdigit())
}

/// `Palette`: partial overrides; tokens left out keep the built-in colours.
pub(crate) fn palette(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<Value> {
    let obj = model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let mut out = Map::new();
    for scheme in ["light", "dark"] {
        let here = at(loc, scheme);
        let colors = match obj.get(scheme) {
            None => Map::new(),
            Some(Value::Object(map)) => {
                let mut colors = Map::new();
                for (token, color) in map {
                    let key_ok = literal(&mut own, &at(&at(&here, token.as_str()), "[key]"), &json!(token), TOKENS);
                    let color = pyval::patterned(&mut own, &at(&here, token.as_str()), color, HEX, is_hex_color);
                    if let (Some(token), Some(color)) = (key_ok, color) {
                        colors.insert(token, json!(color));
                    }
                }
                colors
            }
            Some(_) => {
                own.push_at(here, "dict_type", "Input should be a valid dictionary");
                Map::new()
            }
        };
        out.insert(scheme.into(), Value::Object(colors));
    }
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    Some(Value::Object(out))
}

#[derive(Serialize)]
struct BrandingOut {
    site_name: String,
    logo_url: Option<String>,
    favicon_url: Option<String>,
    background_url: Option<String>,
    /// The user guide's address, when this server serves it (ENC0RE_DOCS_PATH).
    docs_url: Option<String>,
    /// The built-in theme's palette.
    palette: Value,
    default_scheme: Value,
    #[serde(flatten)]
    public: PublicView,
}

fn media_url(value: &Value) -> Option<String> {
    value.as_str().filter(|s| !s.is_empty()).map(|name| format!("/media/{name}"))
}

async fn branding(state: &AppState, db: &mut PgConnection) -> sqlx::Result<BrandingOut> {
    let truthy = |v: Value| settings::truthy(&v).then_some(v);
    let site_name = match truthy(settings::get(&mut *db, "branding.site_name").await?) {
        Some(v) => v,
        None => truthy(settings::get(&mut *db, "group.name").await?).unwrap_or_else(|| json!("Enc0re")),
    };
    let docs = &state.config;
    let docs_url = docs.docs_path.as_ref().filter(|_| docs.docs_dir.join("index.html").is_file()).map(|p| format!("{p}/"));
    Ok(BrandingOut {
        site_name: site_name.as_str().unwrap_or_default().to_owned(),
        logo_url: media_url(&settings::get(&mut *db, "branding.logo").await?),
        favicon_url: media_url(&settings::get(&mut *db, "branding.favicon").await?),
        background_url: media_url(&settings::get(&mut *db, "branding.background").await?),
        docs_url,
        palette: truthy(settings::get(&mut *db, "branding.palette").await?).unwrap_or_else(|| json!({"light": {}, "dark": {}})),
        default_scheme: truthy(settings::get(&mut *db, "branding.default_scheme").await?).unwrap_or_else(|| json!("dark")),
        public: public_view(db).await?,
    })
}

/// Public: the login page is branded too.
async fn get_branding(State(state): State<AppState>) -> ApiResult<Json<BrandingOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(branding(&state, &mut db).await?))
}

/// The group's favicon at a fixed address, for the page's first paint.
async fn get_favicon(State(state): State<AppState>, FullPath(path): FullPath) -> ApiResult<Response> {
    if kind_of(&path) != "favicon" {
        let allow = [(axum::http::header::ALLOW, "PUT, DELETE")];
        return Ok((StatusCode::METHOD_NOT_ALLOWED, allow, Json(json!({"detail": "Method Not Allowed"}))).into_response());
    }
    let favicon = settings::get(&state.pool, "branding.favicon").await?;
    let url = media_url(&favicon).unwrap_or_else(|| "/favicon.svg".into());
    Ok((StatusCode::TEMPORARY_REDIRECT, [(LOCATION, url), (CACHE_CONTROL, "no-cache".into())]).into_response())
}

const BRANDING_KEYS: &[&str] = &["branding.site_name", "branding.palette", "branding.default_scheme"];

async fn snapshot(db: &mut PgConnection, keys: &[&str]) -> sqlx::Result<Map<String, Value>> {
    let mut out = Map::new();
    for key in keys {
        out.insert((*key).to_owned(), settings::get(&mut *db, key).await?);
    }
    Ok(out)
}

/// Record one entry for the settings among `keys` that changed since `before`.
pub(super) async fn record_settings(
    db: &mut PgConnection,
    actor: &crate::models::User,
    action: &str,
    keys: &[&str],
    before: &Map<String, Value>,
    long: &[&str],
) -> sqlx::Result<()> {
    let after = snapshot(db, keys).await?;
    let diff = activity::changes(before, &after, long);
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(db, Some(actor), action, Target::site(), details).await?;
    }
    Ok(())
}

pub(super) async fn settings_before(db: &mut PgConnection, keys: &[&str]) -> sqlx::Result<Map<String, Value>> {
    snapshot(db, keys).await
}

async fn update_branding(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<BrandingOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = model(&mut errors, &base, &value) else { return Err(errors.into_error()) };
    // Each field: left out, or (null | a checked value). null resets to the default.
    let site_name = obj.get("site_name").map(|v| match v {
        Value::Null => Some(None),
        v => pyval::string(&mut errors, &at(&base, "site_name"), v, 0, Some(100)).map(Some),
    });
    let palette_in = obj.get("palette").map(|v| match v {
        Value::Null => Some(None),
        v => palette(&mut errors, &at(&base, "palette"), v).map(Some),
    });
    let scheme = obj.get("default_scheme").map(|v| match v {
        Value::Null => Some(None),
        v => literal(&mut errors, &at(&base, "default_scheme"), v, &["dark", "light", "system"]).map(Some),
    });
    errors.finish()?;
    let by = Some(authed.user.id);
    let mut tx = state.pool.begin().await?;
    let before = snapshot(&mut tx, BRANDING_KEYS).await?;
    if let Some(Some(name)) = site_name {
        let name = name.map(|n| n.trim().to_owned()).filter(|n| !n.is_empty());
        settings::set(&mut *tx, "branding.site_name", &json!(name), by).await?;
    }
    if let Some(Some(palette)) = palette_in {
        settings::set(&mut *tx, "branding.palette", &palette.unwrap_or(Value::Null), by).await?;
    }
    if let Some(Some(scheme)) = scheme {
        settings::set(&mut *tx, "branding.default_scheme", &json!(scheme), by).await?;
    }
    record_settings(&mut tx, &authed.user, "settings.branding", BRANDING_KEYS, &before, &[]).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(branding(&state, &mut db).await?))
}

/// The image kind in the path. FastAPI checks it once per place that takes
/// it: the upload's body reader takes it too, so an upload reports it twice.
fn kind_error(kind: &str, places: usize) -> ApiResult<&'static str> {
    KINDS.iter().copied().find(|k| *k == kind).ok_or_else(|| {
        let mut errors = ValidationErrors::default();
        for _ in 0..places {
            errors.push(&["path", "kind"], "literal_error", "Input should be 'logo', 'favicon' or 'background'");
        }
        errors.into_error()
    })
}

fn kind_of(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or_default()
}

/// Read the raw body, stopping as soon as it exceeds `limit`.
pub(super) async fn limited_body(body: RawBody, limit: usize, too_large: impl Fn() -> ApiError) -> ApiResult<Vec<u8>> {
    let mut body = body;
    let mut data = Vec::new();
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| ApiError::new(StatusCode::BAD_REQUEST, "There was an error parsing the body"))?;
        if let Ok(chunk) = frame.into_data() {
            if data.len() + chunk.len() > limit {
                return Err(too_large());
            }
            data.extend_from_slice(&chunk);
        }
    }
    Ok(data)
}

fn remove_media(state: &AppState, name: &Value) {
    if let Some(name) = name.as_str().filter(|n| media_name_ok(n)) {
        let _ = std::fs::remove_file(state.config.media_dir.join(name));
    }
}

fn io_error(e: std::io::Error) -> ApiError {
    tracing::error!("branding: {e}");
    ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error")
}

/// Body: the image bytes. The type is detected from the bytes, not the headers.
async fn upload_image(
    State(state): State<AppState>,
    Admin(authed): Admin,
    FullPath(path): FullPath,
    body: RawBody,
) -> ApiResult<Json<BrandingOut>> {
    let kind = kind_error(kind_of(&path), 2)?;
    let limit = max_bytes(kind);
    let too_large = || ApiError::new(StatusCode::PAYLOAD_TOO_LARGE, format!("The {kind} must be at most {} KB.", limit / 1024));
    let data = limited_body(body, limit, too_large).await?;
    let rejected = |m: String| ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, m);
    if data.is_empty() {
        return Err(rejected("The upload is empty.".into()));
    }
    let ext = sniff(&data, true).map_err(|ImageRejected(m)| rejected(m))?;
    let name = format!("{kind}-{}.{ext}", &hex::encode(Sha256::digest(&data))[..16]);
    let dir = media_dir(&state.config.media_dir).map_err(io_error)?;
    store_file(&dir, &name, &data).map_err(io_error)?;
    let key = format!("branding.{kind}");
    let mut tx = state.pool.begin().await?;
    let previous = settings::get(&mut *tx, &key).await?;
    settings::set(&mut *tx, &key, &json!(name), Some(authed.user.id)).await?;
    let details = Map::from_iter([("change".to_owned(), json!("uploaded"))]);
    activity::record(&mut tx, Some(&authed.user), "settings.branding_image", Target::new("site", None, kind), details).await?;
    tx.commit().await?;
    if settings::truthy(&previous) && previous != json!(name) {
        remove_media(&state, &previous);
    }
    let mut db = state.pool.acquire().await?;
    Ok(Json(branding(&state, &mut db).await?))
}

async fn delete_image(State(state): State<AppState>, Admin(authed): Admin, FullPath(path): FullPath) -> ApiResult<Json<BrandingOut>> {
    let kind = kind_error(kind_of(&path), 1)?;
    let key = format!("branding.{kind}");
    let mut tx = state.pool.begin().await?;
    let previous = settings::get(&mut *tx, &key).await?;
    settings::set(&mut *tx, &key, &Value::Null, Some(authed.user.id)).await?;
    let details = Map::from_iter([("change".to_owned(), json!("removed"))]);
    activity::record(&mut tx, Some(&authed.user), "settings.branding_image", Target::new("site", None, kind), details).await?;
    tx.commit().await?;
    if settings::truthy(&previous) {
        remove_media(&state, &previous);
    }
    let mut db = state.pool.acquire().await?;
    Ok(Json(branding(&state, &mut db).await?))
}
