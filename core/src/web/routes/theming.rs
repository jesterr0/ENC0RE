//! Themes, site CSS and assets (admins); appearance (each member); the CSS
//! files (the Python core's `enc0re.web.routes.theming`).

use axum::body::{Body as RawBody, Bytes};
use axum::extract::{Path as UrlPath, RawQuery, State};
use axum::http::StatusCode;
use axum::http::header::{CACHE_CONTROL, CONTENT_TYPE, X_CONTENT_TYPE_OPTIONS};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post};
use axum::{Json, Router};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::branding::{media_dir, store_file};
use crate::css::{CssRejected, check_css};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::models::User;
use crate::settings;
use crate::theming::{
    AssetRejected, DEFAULT_THEME_NAME, MAX_ASSET_BYTES, MAX_ASSETS, THEME_COLUMNS, Theme, asset_label, asset_list,
    available_timezones, default_theme_id, personal_enabled, site_text, sniff_asset, stylesheet, theme_by_id, themes,
};
use crate::web::pyval::py_repr;
use crate::web::AppState;
use crate::web::extract::PathParams;
use crate::web::pyval::{self, Loc, at, json_body, literal, loc, model};
use crate::web::routes::branding::{limited_body, palette, record_settings, settings_before};
use crate::web::routes::me::{BUILTIN_THEME, appearance};
use crate::web::session::{Admin, CurrentUser, MaybeSession};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/theming/check-css", post(check_css_only))
        .route("/theming", get(get_theming).patch(update_theming))
        .route("/theming/themes", post(create_theme))
        .route("/theming/themes/{theme_id}", patch(update_theme).delete(delete_theme))
        .route("/theming/assets", post(upload_asset))
        .route("/theming/assets/{name}", delete(delete_asset))
        .route("/account/appearance", get(get_appearance).patch(update_appearance))
}

/// Outside /api: no CSRF check, no session needed.
pub fn media_router() -> Router<AppState> {
    Router::new().route("/media/css/{name}", get(css_file))
}

fn unprocessable(message: impl Into<String>) -> ApiError {
    ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, message)
}

fn css(value: Option<&str>) -> ApiResult<String> {
    check_css(value).map_err(|CssRejected(m)| unprocessable(m))
}

/// The body as a model's fields, or the 422 for a broken body.
fn fields(body: &Bytes) -> ApiResult<(Value, Loc)> {
    let value = json_body(body)?;
    let base = loc(&["body"]);
    let mut errors = ValidationErrors::default();
    model(&mut errors, &base, &value);
    errors.finish()?;
    Ok((value, base))
}

/// A field that may be left out or null: (present, checked value).
fn optional<T>(
    errors: &mut ValidationErrors,
    base: &Loc,
    obj: &Map<String, Value>,
    name: &str,
    check: impl FnOnce(&mut ValidationErrors, &Loc, &Value) -> Option<T>,
) -> Option<Option<T>> {
    match obj.get(name)? {
        Value::Null => Some(None),
        v => check(errors, &at(base, name), v).map(Some),
    }
}

#[derive(serde::Deserialize)]
struct CssIn {
    css: String,
}

/// Check CSS without storing it, so an editor previews only CSS that would save.
async fn check_css_only(CurrentUser(_): CurrentUser, body: Bytes) -> ApiResult<StatusCode> {
    let (value, base) = fields(&body)?;
    let mut errors = ValidationErrors::default();
    let text = pyval::required(&mut errors, &base, value.as_object().expect("checked"), "css")
        .and_then(|v| pyval::string(&mut errors, &at(&base, "css"), v, 0, None));
    errors.finish()?;
    let body = CssIn { css: text.unwrap_or_default() };
    css(Some(&body.css))?;
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- admins

#[derive(Serialize)]
struct ThemeOut {
    id: i64,
    name: String,
    palette: Value,
    css: String,
}

fn theme_out(t: Theme) -> ThemeOut {
    // `Palette.model_validate`: both schemes, whatever was stored.
    let scheme = |k: &str| t.palette.get(k).cloned().filter(Value::is_object).unwrap_or_else(|| json!({}));
    ThemeOut { id: t.id, name: t.name.clone(), palette: json!({"light": scheme("light"), "dark": scheme("dark")}), css: t.css }
}

#[derive(Serialize)]
struct ThemingOut {
    site_css: String,
    personal_css: bool,
    default_theme_id: Option<i64>,
    seasonal: Value,
    themes: Vec<ThemeOut>,
    assets: Vec<Value>,
}

async fn theming_out(db: &mut PgConnection) -> sqlx::Result<ThemingOut> {
    Ok(ThemingOut {
        site_css: site_text(db).await?,
        personal_css: personal_enabled(db).await?,
        default_theme_id: default_theme_id(db).await?,
        seasonal: settings::get(&mut *db, "branding.seasonal").await?,
        themes: themes(db).await?.into_iter().map(theme_out).collect(),
        assets: asset_list(&settings::get(&mut *db, "branding.assets").await?),
    })
}

async fn get_theme(db: &mut PgConnection, theme_id: i64) -> ApiResult<Theme> {
    theme_by_id(db, theme_id).await?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such theme."))
}

async fn get_theming(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<ThemingOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(theming_out(&mut db).await?))
}

const THEMING_KEYS: &[&str] = &["branding.site_css", "branding.personal_css", "branding.default_theme", "branding.seasonal"];

async fn update_theming(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<ThemingOut>> {
    let (value, base) = fields(&body)?;
    let obj = value.as_object().expect("checked");
    let mut errors = ValidationErrors::default();
    let site_css = optional(&mut errors, &base, obj, "site_css", |e, l, v| pyval::string(e, l, v, 0, None));
    let personal = optional(&mut errors, &base, obj, "personal_css", pyval::boolean);
    let default_theme = optional(&mut errors, &base, obj, "default_theme_id", |e, l, v| pyval::int(e, l, v, None, None));
    let seasonal = optional(&mut errors, &base, obj, "seasonal", |e, l, v| literal(e, l, v, &["off", "snow", "auto"]));
    errors.finish()?;
    let by = Some(authed.user.id);
    let mut tx = state.pool.begin().await?;
    let before = settings_before(&mut tx, THEMING_KEYS).await?;
    if let Some(text) = site_css {
        settings::set(&mut *tx, "branding.site_css", &json!(css(text.as_deref())?), by).await?;
    }
    if let Some(Some(personal)) = personal {
        settings::set(&mut *tx, "branding.personal_css", &json!(personal), by).await?;
    }
    if let Some(Some(seasonal)) = seasonal {
        settings::set(&mut *tx, "branding.seasonal", &json!(seasonal), by).await?;
    }
    if let Some(theme_id) = default_theme {
        if let Some(id) = theme_id {
            get_theme(&mut tx, id).await?;
        }
        settings::set(&mut *tx, "branding.default_theme", &json!(theme_id), by).await?;
    }
    record_settings(&mut tx, &authed.user, "settings.theming", THEMING_KEYS, &before, &["branding.site_css"]).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(theming_out(&mut db).await?))
}

/// A theme's name: trimmed, not empty, not taken (case aside), not "Default".
async fn theme_name(db: &mut PgConnection, name: &str, theme_id: Option<i64>) -> ApiResult<String> {
    let name = name.trim().to_owned();
    if name.is_empty() {
        return Err(unprocessable("A theme needs a name."));
    }
    let clash: Option<i64> = sqlx::query_scalar("SELECT id FROM theme WHERE lower(name) = lower($1) AND id <> $2")
        .bind(&name)
        .bind(theme_id.unwrap_or(0))
        .fetch_optional(&mut *db)
        .await?;
    if name.to_lowercase() == DEFAULT_THEME_NAME.to_lowercase() || clash.is_some() {
        return Err(ApiError::conflict(format!("A theme named {} already exists.", py_repr(&name))));
    }
    Ok(name)
}

fn name_taken(e: sqlx::Error) -> ApiError {
    match e {
        sqlx::Error::Database(d) if d.is_unique_violation() => ApiError::conflict("That theme name is taken."),
        e => e.into(),
    }
}

fn theme_target(t: &Theme) -> Target {
    Target::new("theme", Some(t.id), &t.name)
}

async fn create_theme(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Response> {
    let (value, base) = fields(&body)?;
    let obj = value.as_object().expect("checked");
    let mut errors = ValidationErrors::default();
    let name = pyval::required(&mut errors, &base, obj, "name")
        .and_then(|v| pyval::string(&mut errors, &at(&base, "name"), v, 1, Some(64)));
    let palette_in = match obj.get("palette") {
        None => Some(json!({"light": {}, "dark": {}})),
        Some(v) => palette(&mut errors, &at(&base, "palette"), v),
    };
    let css_in = match obj.get("css") {
        None => Some(String::new()),
        Some(v) => pyval::string(&mut errors, &at(&base, "css"), v, 0, None),
    };
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let name = theme_name(&mut tx, &name.unwrap_or_default(), None).await?;
    let text = css(css_in.as_deref())?;
    let theme: Theme = sqlx::query_as(&format!("INSERT INTO theme (name, palette, css) VALUES ($1, $2, $3) RETURNING {THEME_COLUMNS}"))
        .bind(&name)
        .bind(palette_in.unwrap_or_default())
        .bind(&text)
        .fetch_one(&mut *tx)
        .await
        .map_err(name_taken)?;
    activity::record_plain(&mut tx, Some(&authed.user), "settings.theme_created", theme_target(&theme)).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(theme_out(theme))).into_response())
}

async fn update_theme(
    State(state): State<AppState>,
    Admin(authed): Admin,
    PathParams(theme_id): PathParams<i64>,
    body: Bytes,
) -> ApiResult<Json<ThemeOut>> {
    let (value, base) = fields(&body)?;
    let obj = value.as_object().expect("checked");
    let mut errors = ValidationErrors::default();
    let name = optional(&mut errors, &base, obj, "name", |e, l, v| pyval::string(e, l, v, 1, Some(64)));
    let palette_in = optional(&mut errors, &base, obj, "palette", palette);
    let css_in = optional(&mut errors, &base, obj, "css", |e, l, v| pyval::string(e, l, v, 0, None));
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let theme = get_theme(&mut tx, theme_id).await?;
    let fields_of = |t: &Theme| Map::from_iter([
        ("name".to_owned(), json!(t.name)),
        ("palette".to_owned(), t.palette.clone()),
        ("css".to_owned(), json!(t.css)),
    ]);
    let before = fields_of(&theme);
    let mut edited = theme.clone();
    if let Some(Some(name)) = name {
        edited.name = theme_name(&mut tx, &name, Some(theme.id)).await?;
    }
    if let Some(Some(p)) = palette_in {
        edited.palette = p;
    }
    if let Some(Some(text)) = css_in {
        edited.css = css(Some(&text))?;
    }
    let diff = activity::changes(&before, &fields_of(&edited), &["css"]);
    sqlx::query("UPDATE theme SET name = $2, palette = $3, css = $4, updated_at = now() WHERE id = $1")
        .bind(edited.id)
        .bind(&edited.name)
        .bind(&edited.palette)
        .bind(&edited.css)
        .execute(&mut *tx)
        .await
        .map_err(name_taken)?;
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "settings.theme_edited", theme_target(&edited), details).await?;
    }
    tx.commit().await?;
    Ok(Json(theme_out(edited)))
}

/// Members who picked it fall back to the site default (ON DELETE SET NULL).
async fn delete_theme(State(state): State<AppState>, Admin(authed): Admin, PathParams(theme_id): PathParams<i64>) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    let theme = get_theme(&mut tx, theme_id).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "settings.theme_deleted", theme_target(&theme)).await?;
    sqlx::query("DELETE FROM theme WHERE id = $1").bind(theme.id).execute(&mut *tx).await?;
    if settings::get(&mut *tx, "branding.default_theme").await?.as_i64() == Some(theme.id) {
        settings::set(&mut *tx, "branding.default_theme", &Value::Null, Some(authed.user.id)).await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

fn io_error(e: std::io::Error) -> ApiError {
    tracing::error!("assets: {e}");
    ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error")
}

/// Body: the file's bytes. The type is detected from the bytes, not the headers.
async fn upload_asset(
    State(state): State<AppState>,
    Admin(authed): Admin,
    RawQuery(query): RawQuery,
    body: RawBody,
) -> ApiResult<Response> {
    let label = url::form_urlencoded::parse(query.unwrap_or_default().as_bytes())
        .filter(|(k, _)| k == "label")
        .last()
        .map(|(_, v)| v.into_owned())
        .unwrap_or_default();
    if label.chars().count() > 200 {
        return Err(ValidationErrors::default()
            .field(&["query", "label"], "string_too_long", "String should have at most 200 characters")
            .into_error());
    }
    let too_large = || ApiError::new(StatusCode::PAYLOAD_TOO_LARGE, format!("A file must be at most {} KB.", MAX_ASSET_BYTES / 1024));
    let data = limited_body(body, MAX_ASSET_BYTES, too_large).await?;
    if data.is_empty() {
        return Err(unprocessable("The upload is empty."));
    }
    let ext = sniff_asset(&data).map_err(|AssetRejected(m)| unprocessable(m))?;
    let name = format!("asset-{}.{ext}", &hex::encode(Sha256::digest(&data))[..16]);
    let mut tx = state.pool.begin().await?;
    let stored = settings::get(&mut *tx, "branding.assets").await?;
    let mut assets: Vec<Value> = stored
        .as_array()
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter(|a| a.get("file").and_then(Value::as_str) != Some(name.as_str()))
        .collect();
    if assets.len() >= MAX_ASSETS {
        return Err(unprocessable(format!("At most {MAX_ASSETS} files; delete one first.")));
    }
    let dir = media_dir(&state.config.media_dir).map_err(io_error)?;
    store_file(&dir, &name, &data).map_err(io_error)?;
    let label = asset_label(&label, &name);
    let entry = json!({"file": name, "label": label, "bytes": data.len()});
    assets.push(entry);
    settings::set(&mut *tx, "branding.assets", &Value::Array(assets), Some(authed.user.id)).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "settings.asset_uploaded", Target::new("asset", None, &label)).await?;
    tx.commit().await?;
    let out = json!({"file": name, "label": label, "bytes": data.len(), "url": format!("/media/{name}")});
    Ok((StatusCode::CREATED, Json(out)).into_response())
}

async fn delete_asset(State(state): State<AppState>, Admin(authed): Admin, UrlPath(name): UrlPath<String>) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    let assets: Vec<Value> = settings::get(&mut *tx, "branding.assets").await?.as_array().cloned().unwrap_or_default();
    let kept: Vec<Value> = assets.iter().filter(|a| a.get("file").and_then(Value::as_str) != Some(name.as_str())).cloned().collect();
    if kept.len() == assets.len() {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "No such file."));
    }
    settings::set(&mut *tx, "branding.assets", &Value::Array(kept), Some(authed.user.id)).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "settings.asset_deleted", Target::new("asset", None, &name)).await?;
    tx.commit().await?;
    let _ = std::fs::remove_file(state.config.media_dir.join(&name));
    Ok(StatusCode::NO_CONTENT)
}

// ---------------------------------------------------------------- members

#[derive(Serialize)]
struct AppearanceOut {
    theme_id: Option<i64>,
    color_scheme: Option<String>,
    custom_css: String,
    css_url: Option<String>,
    personal_css: bool,
    seasonal_effects: bool,
    time_zone: Option<String>,
    date_format: Option<String>,
}

async fn appearance_out(db: &mut PgConnection, user: &User) -> sqlx::Result<AppearanceOut> {
    let a = appearance(db, user).await?;
    Ok(AppearanceOut {
        theme_id: a.theme_id,
        color_scheme: a.color_scheme,
        custom_css: user.custom_css.clone(),
        css_url: a.css_url,
        personal_css: personal_enabled(db).await?,
        seasonal_effects: a.seasonal_effects,
        time_zone: a.time_zone,
        date_format: a.date_format,
    })
}

async fn get_appearance(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<AppearanceOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(appearance_out(&mut db, &authed.user).await?))
}

async fn update_appearance(
    State(state): State<AppState>,
    CurrentUser(mut authed): CurrentUser,
    body: Bytes,
) -> ApiResult<Json<AppearanceOut>> {
    let (value, base) = fields(&body)?;
    let obj = value.as_object().expect("checked");
    let mut errors = ValidationErrors::default();
    let theme_id = optional(&mut errors, &base, obj, "theme_id", |e, l, v| pyval::int(e, l, v, None, None));
    let scheme = optional(&mut errors, &base, obj, "color_scheme", |e, l, v| literal(e, l, v, &["dark", "light"]));
    let custom_css = optional(&mut errors, &base, obj, "custom_css", |e, l, v| pyval::string(e, l, v, 0, None));
    let seasonal = optional(&mut errors, &base, obj, "seasonal_effects", pyval::boolean);
    let time_zone = optional(&mut errors, &base, obj, "time_zone", |e, l, v| pyval::string(e, l, v, 0, Some(64)));
    let date_format = optional(&mut errors, &base, obj, "date_format", |e, l, v| literal(e, l, v, &["ymd", "dmy", "mdy"]));
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    let user = &mut authed.user;
    if let Some(zone) = time_zone {
        if zone.as_ref().is_some_and(|z| !available_timezones().contains(z)) {
            return Err(unprocessable("Unknown time zone."));
        }
        user.time_zone = zone;
    }
    if let Some(format) = date_format {
        user.date_format = format;
    }
    if let Some(id) = theme_id {
        if let Some(id) = id.filter(|id| *id != BUILTIN_THEME) {
            get_theme(&mut tx, id).await?;
        }
        user.builtin_theme = id == Some(BUILTIN_THEME);
        user.theme_id = id.filter(|id| *id != BUILTIN_THEME);
    }
    if let Some(scheme) = scheme {
        user.color_scheme = scheme;
    }
    if let Some(Some(on)) = seasonal {
        user.seasonal_effects = on;
    }
    if let Some(text) = custom_css {
        let text = css(text.as_deref())?;
        if !text.is_empty() && !personal_enabled(&mut tx).await? {
            return Err(ApiError::conflict("Personal CSS is turned off here."));
        }
        user.custom_css = text;
    }
    sqlx::query(
        "UPDATE app_user SET time_zone = $2, date_format = $3, builtin_theme = $4, theme_id = $5, \
         color_scheme = $6, seasonal_effects = $7, custom_css = $8 WHERE id = $1",
    )
    .bind(user.id)
    .bind(&user.time_zone)
    .bind(&user.date_format)
    .bind(user.builtin_theme)
    .bind(user.theme_id)
    .bind(&user.color_scheme)
    .bind(user.seasonal_effects)
    .bind(&user.custom_css)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(appearance_out(&mut db, &authed.user).await?))
}

// ---------------------------------------------------------------- stylesheets

fn not_found(cache: Option<&'static str>) -> Response {
    let mut response = (StatusCode::NOT_FOUND, Json(json!({"detail": "Not Found"}))).into_response();
    if let Some(cache) = cache {
        response.headers_mut().insert(CACHE_CONTROL, cache.parse().expect("a header value"));
    }
    response
}

async fn css_file(State(state): State<AppState>, MaybeSession(session): MaybeSession, UrlPath(name): UrlPath<String>) -> Response {
    const PRIVATE: &str = "private, no-store";
    let personal = name.starts_with("user-");
    if personal {
        let own = session.as_ref().is_some_and(|s| name.starts_with(&format!("user-{}-", s.user.id)));
        if !own {
            return not_found(Some(PRIVATE));
        }
    }
    let text = match state.pool.acquire().await {
        Ok(mut db) => stylesheet(&mut db, &name).await,
        Err(e) => Err(e),
    };
    let text = match text {
        Ok(t) => t,
        Err(e) => return ApiError::from(e).into_response(),
    };
    let cache = if personal { PRIVATE } else { "public, max-age=31536000, immutable" };
    let Some(text) = text else {
        return not_found(personal.then_some(cache));
    };
    (
        [(CONTENT_TYPE, "text/css; charset=utf-8"), (CACHE_CONTROL, cache), (X_CONTENT_TYPE_OPTIONS, "nosniff")],
        text,
    )
        .into_response()
}
