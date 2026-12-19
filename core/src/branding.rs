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
