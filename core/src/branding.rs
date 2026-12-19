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
