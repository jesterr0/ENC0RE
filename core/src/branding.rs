//! Uploaded images (the Python core's `enc0re.branding`): the media folder and
//! telling an image's type from its bytes.

use std::path::{Path, PathBuf};

/// The media folder, created when missing.
pub fn media_dir(configured: &Path) -> std::io::Result<PathBuf> {
    std::fs::create_dir_all(configured)?;
    Ok(configured.to_path_buf())
}

/// The file extension for supported raster image bytes (PNG, JPEG, WebP, GIF, ICO).
pub fn sniff_raster(data: &[u8]) -> Option<&'static str> {
    if data.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some("png")
    } else if data.starts_with(b"\xff\xd8\xff") {
        Some("jpg")
    } else if data.len() >= 12 && &data[..4] == b"RIFF" && &data[8..12] == b"WEBP" {
        Some("webp")
    } else if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") {
        Some("gif")
    } else if data.starts_with(b"\x00\x00\x01\x00") {
        Some("ico")
    } else {
        None
    }
}

/// Why an image is refused.
#[derive(Debug, PartialEq)]
pub struct ImageRejected(pub String);

/// The file extension for supported image bytes (SVG only when allowed, and
/// only once it passes `check_svg`).
pub fn sniff(data: &[u8], allow_svg: bool) -> Result<&'static str, ImageRejected> {
    if let Some(ext) = sniff_raster(data) {
        return Ok(ext);
    }
    let head = &data[..data.len().min(1024)];
    let head: Vec<u8> = head
        .iter()
        .skip_while(|b| matches!(b, 0xEF | 0xBB | 0xBF | b' ' | b'\t' | b'\r' | b'\n'))
        .map(u8::to_ascii_lowercase)
        .collect();
    let early: Vec<u8> = data[..data.len().min(4096)].iter().map(u8::to_ascii_lowercase).collect();
    if allow_svg
        && (head.starts_with(b"<svg") || head.starts_with(b"<?xml") || head.starts_with(b"<!--"))
        && contains(&early, b"<svg")
    {
        check_svg(data)?;
        return Ok("svg");
    }
    Err(ImageRejected("Use a PNG, JPEG, WebP, GIF, ICO, or SVG image.".into()))
}

fn contains(haystack: &[u8], needle: &[u8]) -> bool {
    haystack.windows(needle.len()).any(|w| w == needle)
}

const DANGEROUS_TAGS: &[&str] = &["script", "foreignobject", "iframe", "object", "embed", "handler"];

/// Refuse SVG that could run script or load other resources. The reason given
/// for XML that does not parse is the parser's own, so its wording differs
/// from the Python core's (expat).
pub fn check_svg(data: &[u8]) -> Result<(), ImageRejected> {
    let lowered: Vec<u8> = data.iter().map(u8::to_ascii_lowercase).collect();
    // DTDs enable entity expansion attacks and external entity loading.
    if contains(&lowered, b"<!doctype") || contains(&lowered, b"<!entity") {
        return Err(ImageRejected("SVG files with a DOCTYPE or entities are not allowed.".into()));
    }
    let invalid = |e: &dyn std::fmt::Display| ImageRejected(format!("The SVG is not valid XML: {e}"));
    let text = std::str::from_utf8(data).map_err(|e| invalid(&e))?;
    let doc = roxmltree::Document::parse(text).map_err(|e| invalid(&e))?;
    let root = doc.root_element();
    if root.tag_name().name().to_lowercase() != "svg" {
        return Err(ImageRejected("The file's root element is not <svg>.".into()));
    }
    for el in root.descendants().filter(|n| n.is_element()) {
        let tag = el.tag_name().name().to_lowercase();
        if DANGEROUS_TAGS.contains(&tag.as_str()) {
            return Err(ImageRejected(format!("SVG <{tag}> elements are not allowed.")));
        }
        for attr in el.attributes() {
            let local = attr.name().to_lowercase();
            if local.starts_with("on") {
                return Err(ImageRejected("SVG event handler attributes are not allowed.".into()));
            }
            if local == "href" && !attr.value().trim().starts_with('#') {
                return Err(ImageRejected("SVG links to other resources are not allowed.".into()));
            }
        }
        if tag == "style" {
            // ElementTree's `text`: the text before the first child element.
            let text: String = el
                .children()
                .take_while(|n| !n.is_element())
                .filter(|n| n.is_text())
                .filter_map(|n| n.text())
                .collect();
            if text.contains("@import") || text.contains("url(") {
                return Err(ImageRejected("SVG styles may not load other resources.".into()));
            }
        }
    }
    Ok(())
}

/// Write `data` as `name` in `dir` unless it is there already (names are content hashes).
pub fn store_file(dir: &Path, name: &str, data: &[u8]) -> std::io::Result<()> {
    let target = dir.join(name);
    if !target.exists() {
        let tmp = dir.join(format!("{name}.tmp"));
        std::fs::write(&tmp, data)?;
        std::fs::rename(&tmp, &target)?;
    }
    Ok(())
}

/// `ENC0RE_BRANDING_*` values for settings that were never stored (the Python
/// core's `branding.seed_from_env`, run by `enc0re migrate`). Returns what was
/// seeded; an invalid value fails the whole seed, as in Python.
pub async fn seed_from_env(pool: &sqlx::PgPool, config: &crate::config::Config) -> anyhow::Result<Vec<&'static str>> {
    use anyhow::Context;
    use serde_json::{Value, json};
    use sha2::{Digest, Sha256};

    use crate::error::ValidationErrors;
    use crate::settings;
    use crate::web::routes::branding::{max_bytes, palette};

    async fn unset(db: &mut sqlx::PgConnection, key: &str) -> sqlx::Result<bool> {
        let row: Option<String> = sqlx::query_scalar("SELECT key FROM instance_setting WHERE key = $1")
            .bind(key)
            .fetch_optional(db)
            .await?;
        Ok(row.is_none())
    }

    let mut tx = pool.begin().await?;
    let mut seeded = Vec::new();
    if !config.branding_site_name.is_empty() && unset(&mut tx, "branding.site_name").await? {
        let name = crate::web::pyval::py_strip(&config.branding_site_name);
        settings::set(&mut *tx, "branding.site_name", &json!(name), None).await?;
        seeded.push("site_name");
    }
    if !config.branding_palette.is_empty() && unset(&mut tx, "branding.palette").await? {
        let raw: Value = serde_json::from_str(&config.branding_palette).context("ENC0RE_BRANDING_PALETTE is not JSON")?;
        let mut errors = ValidationErrors::default();
        let Some(value) = palette(&mut errors, &Vec::new(), &raw) else {
            anyhow::bail!("ENC0RE_BRANDING_PALETTE is not a valid palette: {}", Value::from(errors.entries().to_vec()));
        };
        settings::set(&mut *tx, "branding.palette", &value, None).await?;
        seeded.push("palette");
    }
    for (kind, path) in [("logo", &config.branding_logo_file), ("favicon", &config.branding_favicon_file)] {
        if path.is_empty() {
            continue;
        }
        let key = format!("branding.{kind}");
        if !unset(&mut tx, &key).await? {
            continue;
        }
        let data = std::fs::read(path).with_context(|| format!("ENC0RE_BRANDING_{}_FILE: {path}", kind.to_uppercase()))?;
        if data.is_empty() {
            anyhow::bail!("The upload is empty.");
        }
        if data.len() > max_bytes(kind) {
            anyhow::bail!("The {kind} must be at most {} KB.", max_bytes(kind) / 1024);
        }
        let ext = sniff(&data, true).map_err(|ImageRejected(m)| anyhow::anyhow!(m))?;
        let name = format!("{kind}-{}.{ext}", &hex::encode(Sha256::digest(&data))[..16]);
        store_file(&media_dir(&config.media_dir)?, &name, &data)?;
        settings::set(&mut *tx, &key, &json!(name), None).await?;
        seeded.push(kind);
    }
    tx.commit().await?;
    if !seeded.is_empty() {
        tracing::info!("seeded branding from environment: {}", seeded.join(", "));
    }
    Ok(seeded)
}
