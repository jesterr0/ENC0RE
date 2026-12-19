//! Themes, site CSS, personal CSS, and the files that CSS may use (the Python
//! core's `enc0re.theming`).
//!
//! The cascade, lowest to highest: app.css → site CSS → the visitor's theme
//! (its palette, then its CSS) → the member's personal CSS. The built-in theme
//! "Default" (id None) is the app.css palette plus `branding.palette`.
//!
//! Each layer is served at /media/css/<kind>-<key>-<hash>.css, built from the
//! database on request. The hash is of the current text, so a URL can be
//! cached forever and a stale one stops resolving.

use std::collections::BTreeSet;
use std::path::Path;
use std::sync::OnceLock;

use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::branding::{ImageRejected, sniff};
use crate::css::palette_css;
use crate::models::User;
use crate::settings;
use crate::web::routes::me::stylesheet_url;

pub const DEFAULT_THEME_NAME: &str = "Default";
pub const MAX_ASSET_BYTES: usize = 1024 * 1024;
pub const MAX_ASSETS: usize = 50;

#[derive(Clone, Debug, FromRow)]
pub struct Theme {
    pub id: i64,
    pub name: String,
    pub palette: Value,
    pub css: String,
}

pub const THEME_COLUMNS: &str = "id, name, palette, css";

pub async fn site_text(db: &mut PgConnection) -> sqlx::Result<String> {
    settings::get_str(&mut *db, "branding.site_css").await
}

/// The built-in theme when `theme` is None.
pub async fn theme_text(db: &mut PgConnection, theme: Option<&Theme>) -> sqlx::Result<String> {
    Ok(match theme {
        None => palette_css(&settings::get(&mut *db, "branding.palette").await?),
        Some(t) => [palette_css(&t.palette), t.css.clone()].into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>().join("\n"),
    })
}

pub async fn personal_enabled(db: &mut PgConnection) -> sqlx::Result<bool> {
    settings::get_bool(&mut *db, "branding.personal_css").await
}

pub async fn user_text(db: &mut PgConnection, user: &User) -> sqlx::Result<String> {
    Ok(if personal_enabled(db).await? { user.custom_css.clone() } else { String::new() })
}

pub async fn themes(db: &mut PgConnection) -> sqlx::Result<Vec<Theme>> {
    sqlx::query_as(&format!("SELECT {THEME_COLUMNS} FROM theme ORDER BY lower(name)")).fetch_all(db).await
}

pub async fn theme_by_id(db: &mut PgConnection, id: i64) -> sqlx::Result<Option<Theme>> {
    sqlx::query_as(&format!("SELECT {THEME_COLUMNS} FROM theme WHERE id = $1")).bind(id).fetch_optional(db).await
}

#[derive(Serialize)]
pub struct ThemeChoice {
    /// None: the built-in theme.
    pub id: Option<i64>,
    pub name: String,
    pub css_url: Option<String>,
}

/// Public: every theme a visitor can pick, the built-in one first.
pub async fn theme_list(db: &mut PgConnection) -> sqlx::Result<Vec<ThemeChoice>> {
    let builtin = theme_text(db, None).await?;
    let mut out = vec![ThemeChoice {
        id: None,
        name: DEFAULT_THEME_NAME.into(),
        css_url: stylesheet_url("theme", "default", &builtin),
    }];
    for t in themes(db).await? {
        let text = theme_text(db, Some(&t)).await?;
        out.push(ThemeChoice { id: Some(t.id), css_url: stylesheet_url("theme", &t.id.to_string(), &text), name: t.name });
    }
    Ok(out)
}

/// The stored default, or None if it was never set or its theme is gone.
pub async fn default_theme_id(db: &mut PgConnection) -> sqlx::Result<Option<i64>> {
    let Some(id) = settings::get(&mut *db, "branding.default_theme").await?.as_i64() else { return Ok(None) };
    Ok(theme_by_id(db, id).await?.map(|t| t.id))
}

#[derive(Serialize)]
pub struct PublicView {
    pub themes: Vec<ThemeChoice>,
    pub default_theme_id: Option<i64>,
    pub site_css_url: Option<String>,
    pub personal_css: bool,
    pub seasonal: Value,
}

pub async fn public_view(db: &mut PgConnection) -> sqlx::Result<PublicView> {
    let site = site_text(db).await?;
    Ok(PublicView {
        themes: theme_list(db).await?,
        default_theme_id: default_theme_id(db).await?,
        site_css_url: stylesheet_url("site", "default", &site),
        personal_css: personal_enabled(db).await?,
        seasonal: settings::get(&mut *db, "branding.seasonal").await?,
    })
}

/// `^(site|theme|user)-(default|\d{1,18})-([0-9a-f]{16})\.css$`
fn parse_stylesheet_name(name: &str) -> Option<(&str, &str, &str)> {
    let stem = name.strip_suffix(".css")?;
    let (kind, rest) = stem.split_once('-')?;
    let (key, digest) = rest.rsplit_once('-')?;
    let key_ok = key == "default" || ((1..=18).contains(&key.len()) && key.bytes().all(|b| b.is_ascii_digit()));
    let digest_ok = digest.len() == 16 && digest.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    (matches!(kind, "site" | "theme" | "user") && key_ok && digest_ok).then_some((kind, key, digest))
}

/// The text behind a /media/css/ name, or None when it is unknown or out of date.
pub async fn stylesheet(db: &mut PgConnection, name: &str) -> sqlx::Result<Option<String>> {
    let Some((kind, key, digest)) = parse_stylesheet_name(name) else { return Ok(None) };
    let text = match (kind, key) {
        ("site", "default") => site_text(db).await?,
        ("theme", "default") => theme_text(db, None).await?,
        ("theme", id) => match theme_by_id(db, id.parse().unwrap_or(-1)).await? {
            Some(t) => theme_text(db, Some(&t)).await?,
            None => return Ok(None),
        },
        ("user", id) if id != "default" => match User::by_id(&mut *db, id.parse().unwrap_or(-1)).await? {
            Some(u) if u.is_active => user_text(db, &u).await?,
            _ => String::new(),
        },
        _ => return Ok(None),
    };
    let current = stylesheet_url(kind, key, &text);
    Ok(current.filter(|url| url.ends_with(&format!("-{digest}.css"))).map(|_| text))
}

// ---------------------------------------------------------------- assets

#[derive(Debug, PartialEq)]
pub struct AssetRejected(pub String);

pub fn sniff_asset(data: &[u8]) -> Result<&'static str, AssetRejected> {
    if data.starts_with(b"wOF2") {
        return Ok("woff2");
    }
    if data.starts_with(b"wOFF") {
        return Ok("woff");
    }
    sniff(data, true).map_err(|ImageRejected(message)| {
        if message.starts_with("Use a ") {
            AssetRejected("Use a WOFF2 or WOFF font, or a PNG, JPEG, WebP, GIF, ICO, or SVG image.".into())
        } else {
            AssetRejected(message) // an SVG that failed its checks
        }
    })
}

/// Python's `label.strip()[:100] or name`.
pub fn asset_label(label: &str, name: &str) -> String {
    let label: String = label.trim().chars().take(100).collect();
    if label.is_empty() { name.to_owned() } else { label }
}

pub fn asset_list(assets: &Value) -> Vec<Value> {
    assets
        .as_array()
        .map(|list| {
            list.iter()
                .map(|a| {
                    let mut entry = a.as_object().cloned().unwrap_or_default();
                    let file = entry.get("file").and_then(Value::as_str).unwrap_or_default().to_owned();
                    entry.insert("url".into(), json!(format!("/media/{file}")));
                    Value::Object(entry)
                })
                .collect()
        })
        .unwrap_or_default()
}

// ---------------------------------------------------------------- time zones

/// The search path Python's `zoneinfo` uses by default.
const TZPATH: &[&str] = &["/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/usr/share/lib/zoneinfo", "/etc/zoneinfo"];

/// `zoneinfo.available_timezones()`: every TZif file under the search path,
/// leaving out `right/`, `posix/` and `posixrules`.
pub fn available_timezones() -> &'static BTreeSet<String> {
    static ZONES: OnceLock<BTreeSet<String>> = OnceLock::new();
    ZONES.get_or_init(|| {
        let mut zones = BTreeSet::new();
        for root in TZPATH {
            let root = Path::new(root);
            if root.exists() {
                walk_zones(root, root, &mut zones);
            }
        }
        zones.remove("posixrules");
        zones
    })
}

fn walk_zones(root: &Path, dir: &Path, zones: &mut BTreeSet<String>) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        // os.walk follows the type of the link target only for listing.
        let is_dir = path.is_dir();
        if is_dir {
            let name = entry.file_name();
            if dir == root && (name == "right" || name == "posix") {
                continue;
            }
            // os.walk does not descend into symlinked directories.
            if entry.file_type().is_ok_and(|t| t.is_symlink()) {
                continue;
            }
            walk_zones(root, &path, zones);
            continue;
        }
        let Ok(key) = path.strip_prefix(root) else { continue };
        let key = key.to_string_lossy().replace(std::path::MAIN_SEPARATOR, "/");
        if key.is_empty() || zones.contains(&key) {
            continue;
        }
        let mut magic = [0u8; 4];
        let ok = std::fs::File::open(&path).and_then(|mut f| std::io::Read::read_exact(&mut f, &mut magic)).is_ok();
        if ok && &magic == b"TZif" {
            zones.insert(key);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stylesheet_names() {
        assert_eq!(parse_stylesheet_name("site-default-0123456789abcdef.css"), Some(("site", "default", "0123456789abcdef")));
        assert_eq!(parse_stylesheet_name("user-12-0123456789abcdef.css"), Some(("user", "12", "0123456789abcdef")));
        assert_eq!(parse_stylesheet_name("user-x-0123456789abcdef.css"), None);
        assert_eq!(parse_stylesheet_name("theme-1-0123456789ABCDEF.css"), None);
    }
}
