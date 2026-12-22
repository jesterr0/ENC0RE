//! Files of the Tools module's releases, and the plugin repository made of
//! them (docs/reference/contracts/read-api.md, `/plugins.json`).
//!
//! The bytes are kept as `files/<sha256>` in the media folder, which /media/
//! never serves: a download asks for a login or a token. A ZIP that holds an
//! `<app>-plugin.toml` is a plugin for that app; only the manifest is read, and
//! nothing is unpacked or run.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection, PgPool};

use crate::time::Ts;

pub const MAX_FILE_BYTES: usize = 128 * 1024 * 1024;
pub const MAX_FILES: usize = 20;
pub const MAX_FILE_NAME: usize = 200;
const MAX_MANIFEST: u64 = 64 * 1024;
const MAX_ENTRIES: usize = 10_000;
/// Held while a stored file and its row are added or removed together.
const FILES_LOCK: i64 = 7_340_010;

/// What a plugin says of itself, in the plugin repository's words.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Plugin {
    /// The program it is for: `nfoforge` for `nfoforge-plugin.toml`.
    pub app: String,
    pub id: String,
    pub name: String,
    pub version: String,
    pub api: i64,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub author: String,
    #[serde(default)]
    pub homepage: String,
    #[serde(default)]
    pub min_app: String,
    /// The Python and system a compiled plugin is for; blank for any.
    #[serde(default)]
    pub python: String,
    #[serde(default)]
    pub platform: String,
}

#[derive(Clone, Debug, FromRow)]
pub struct ToolFile {
    pub id: i64,
    pub release_id: Option<i64>,
    pub name: String,
    pub size: i64,
    pub sha256: String,
    pub plugin: Option<Value>,
}

pub const COLUMNS: &str = "id, release_id, name, size, sha256, plugin";

impl ToolFile {
    pub fn plugin(&self) -> Option<Plugin> {
        self.plugin.clone().and_then(|p| serde_json::from_value(p).ok())
    }
}

// ---------------------------------------------------------------- the stored bytes

/// The folder of the stored files, created when missing.
pub fn folder(media_dir: &Path) -> std::io::Result<PathBuf> {
    let dir = media_dir.join("files");
    std::fs::create_dir_all(&dir)?;
    Ok(dir)
}

pub fn stored(media_dir: &Path, sha256: &str) -> PathBuf {
    media_dir.join("files").join(sha256)
}

pub struct Upload<'a> {
    pub path: &'a Path,
    pub tool_id: i64,
    pub name: &'a str,
    pub size: i64,
    pub sha256: &'a str,
}

/// Move an uploaded temporary file to its place and record it.
pub async fn add(
    db: &mut PgConnection,
    media_dir: &Path,
    upload: Upload<'_>,
    plugin: Option<&Plugin>,
) -> anyhow::Result<ToolFile> {
    lock(db).await?;
    let target = stored(media_dir, upload.sha256);
    if !target.is_file() {
        std::fs::rename(upload.path, target)?;
    }
    Ok(sqlx::query_as(&format!(
        "INSERT INTO tool_file (tool_id, name, size, sha256, plugin) VALUES ($1, $2, $3, $4, $5) RETURNING {COLUMNS}"
    ))
    .bind(upload.tool_id)
    .bind(upload.name)
    .bind(upload.size)
    .bind(upload.sha256)
    .bind(plugin.map(|p| json!(p)))
    .fetch_one(db)
    .await?)
}

async fn lock(db: &mut PgConnection) -> sqlx::Result<()> {
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(FILES_LOCK).execute(db).await?;
    Ok(())
}

/// Remove uploads that were never published (after a day) and stored files
/// that no release has any more. A failure is logged: the next one tries again.
pub async fn sweep(pool: &PgPool, media_dir: &Path) {
    if let Err(e) = try_sweep(pool, media_dir).await {
        tracing::warn!("removing unused tool files: {e}");
    }
}

async fn try_sweep(pool: &PgPool, media_dir: &Path) -> anyhow::Result<()> {
    let dir = folder(media_dir)?;
    let mut tx = pool.begin().await?;
    lock(&mut tx).await?;
    sqlx::query("DELETE FROM tool_file WHERE release_id IS NULL AND created_at < now() - interval '1 day'")
        .execute(&mut *tx)
        .await?;
    let used: HashSet<String> =
        sqlx::query_scalar("SELECT DISTINCT sha256::text FROM tool_file").fetch_all(&mut *tx).await?.into_iter().collect();
    for entry in std::fs::read_dir(&dir)?.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let unused = if name.ends_with(".tmp") {
            // An upload in progress has one too.
            entry.metadata()?.modified()?.elapsed().is_ok_and(|age| age.as_secs() > 24 * 60 * 60)
        } else {
            !used.contains(&name)
        };
        if unused {
            std::fs::remove_file(entry.path())?;
        }
    }
    tx.commit().await?;
    Ok(())
}

// ---------------------------------------------------------------- reading a ZIP

static MANIFEST: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^(?:[^/]+/)?([a-z0-9]+)-plugin\.toml$").unwrap());
static PLUGIN_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$").unwrap());
static VERSION: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^\d+(?:\.\d+)*[A-Za-z0-9.+-]*$").unwrap());
/// plugin-1.0-cp313-win_amd64.zip, for what the names inside do not say.
static NAME_TAG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"-cp3(\d+)-([a-z0-9]+_[a-z0-9_]+)$").unwrap());
static WINDOWS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\.cp3(\d+)-(win_[a-z0-9]+|win32)\.pyd$").unwrap());
static LINUX: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\.cpython-3(\d+)-([a-z0-9_]+)-linux-(?:gnu|musl)\w*\.so$").unwrap());

/// The plugin in an uploaded file, None when it is any other file, or why a
/// plugin can't be offered as it is.
pub fn inspect(path: &Path, name: &str) -> Result<Option<Plugin>, String> {
    if !name.to_lowercase().ends_with(".zip") {
        return Ok(None);
    }
    let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let not_a_zip = |_| "This is not a ZIP that can be read.".to_owned();
    let mut zip = zip::ZipArchive::new(file).map_err(not_a_zip)?;
    if zip.len() > MAX_ENTRIES {
        return Err(format!("The ZIP has more than {MAX_ENTRIES} files."));
    }
    let names: Vec<String> = zip.file_names().map(|n| n.map(Into::into)).collect::<Result<_, _>>().map_err(not_a_zip)?;
    let mut manifests: Vec<(String, String)> = names
        .iter()
        .filter_map(|n| MANIFEST.captures(n).map(|c| (n.clone(), c[1].to_owned())))
        .collect();
    // The one at the top, else the one in the ZIP's only plugin folder.
    manifests.sort_by_key(|(n, _)| n.contains('/'));
    let Some((manifest, app)) = manifests.first().cloned() else { return Ok(None) };
    if manifests.len() > 1 && manifests[1].0.contains('/') == manifest.contains('/') {
        return Err("The ZIP holds more than one plugin.".into());
    }
    let title = manifest.rsplit('/').next().unwrap_or_default().to_owned();
    let unreadable = |e: &dyn std::fmt::Display| format!("Its {title} can't be read: {e}");
    let mut text = String::new();
    let entry = zip.by_name(&manifest).map_err(|e| unreadable(&e))?;
    entry.take(MAX_MANIFEST + 1).read_to_string(&mut text).map_err(|e| unreadable(&e))?;
    if text.len() as u64 > MAX_MANIFEST {
        return Err(format!("Its {title} is too large."));
    }
    let table: toml::Table = text.parse().map_err(|e: toml::de::Error| unreadable(&e.message()))?;
    let get = |key: &str| table.get(key).and_then(toml::Value::as_str).map(str::trim).unwrap_or_default().to_owned();
    let (id, version, api) = (get("id"), get("version"), table.get("api_version").and_then(toml::Value::as_integer));
    let Some(api) = api.filter(|_| !id.is_empty() && !version.is_empty()) else {
        return Err(format!("Its {title} must have an id, a version and an api_version."));
    };
    if !PLUGIN_ID.is_match(&id) {
        return Err(format!("The id in its {title} may have letters, digits, dots, dashes and underscores."));
    }
    if version.len() > 50 || !VERSION.is_match(&version) {
        return Err(format!("The version in its {title} must be a number such as 1.2.0."));
    }
    let stem = &name[..name.len() - 4];
    let (python, platform) = made_for(stem, &names)?;
    let named = get("name");
    Ok(Some(Plugin {
        app,
        name: if named.is_empty() { id.clone() } else { named },
        id,
        version,
        api,
        summary: get("summary"),
        author: get("author"),
        homepage: get("homepage"),
        min_app: get("min_app"),
        python,
        platform,
    }))
}

/// The Python and system a compiled plugin was made for, blank for any.
fn made_for(stem: &str, names: &[String]) -> Result<(String, String), String> {
    if let Some(tag) = NAME_TAG.captures(stem) {
        return Ok((format!("3.{}", &tag[1]), tag[2].to_owned()));
    }
    let mut found = BTreeSet::new();
    for name in names.iter().filter(|n| n.ends_with(".pyd") || n.ends_with(".so")) {
        found.insert(if let Some(tag) = WINDOWS.captures(name) {
            Some((format!("3.{}", &tag[1]), tag[2].to_owned()))
        } else {
            LINUX.captures(name).map(|tag| (format!("3.{}", &tag[1]), format!("linux_{}", &tag[2])))
        });
    }
    let several = found.len() > 1;
    match found.pop_first() {
        None => Ok(Default::default()),
        Some(Some(system)) if !several => Ok(system),
        _ => Err("It is compiled, and its files don't say for which one system. Say so in its name, such as \
                  my-plugin-1.0-cp313-win_amd64.zip."
            .to_owned()),
    }
}

// ---------------------------------------------------------------- a release's files

/// Why these files can't be one release of the tool, or None.
pub async fn problem(db: &mut PgConnection, tool_id: i64, version: &str, files: &[ToolFile]) -> sqlx::Result<Option<String>> {
    if files.len() > MAX_FILES {
        return Ok(Some(format!("A release has at most {MAX_FILES} files.")));
    }
    let mut names = HashSet::new();
    let mut systems = HashMap::new();
    let release = version.strip_prefix(['v', 'V']).unwrap_or(version);
    for file in files {
        if !names.insert(file.name.to_lowercase()) {
            return Ok(Some(format!("Two files are named {}.", file.name)));
        }
        let Some(p) = file.plugin() else { continue };
        if p.version != release {
            return Ok(Some(format!("{} says it is version {}, not {version}.", file.name, p.version)));
        }
        if let Some(other) = systems.insert((p.app.clone(), p.id.clone(), p.python.clone(), p.platform.clone()), &file.name) {
            return Ok(Some(format!("{other} and {} are the same plugin for the same system.", file.name)));
        }
        let elsewhere: Option<String> = sqlx::query_scalar(
            "SELECT t.name FROM tool_file f JOIN tool t ON t.id = f.tool_id \
             WHERE f.tool_id <> $1 AND f.release_id IS NOT NULL AND f.plugin->>'app' = $2 AND f.plugin->>'id' = $3 LIMIT 1",
        )
        .bind(tool_id)
        .bind(&p.app)
        .bind(&p.id)
        .fetch_optional(&mut *db)
        .await?;
        if let Some(tool) = elsewhere {
            return Ok(Some(format!("The plugin {} belongs to the tool {tool}.", p.id)));
        }
    }
    Ok(None)
}

pub async fn of_releases(db: &mut PgConnection, releases: &[i64]) -> sqlx::Result<HashMap<i64, Vec<ToolFile>>> {
    let rows: Vec<ToolFile> =
        sqlx::query_as(&format!("SELECT {COLUMNS} FROM tool_file WHERE release_id = ANY($1) ORDER BY lower(name), id"))
            .bind(releases)
            .fetch_all(db)
            .await?;
    let mut out: HashMap<i64, Vec<ToolFile>> = HashMap::new();
    for row in rows {
        out.entry(row.release_id.unwrap_or_default()).or_default().push(row);
    }
    Ok(out)
}

// ---------------------------------------------------------------- the plugin repository

#[derive(FromRow)]
struct Listed {
    #[sqlx(flatten)]
    file: ToolFile,
    changelog: String,
    created_at: Ts,
}

/// The index of every published plugin, in the format NfoForge reads: schema 1.
pub async fn repository(db: &mut PgConnection, name: &str) -> sqlx::Result<Value> {
    let rows: Vec<Listed> = sqlx::query_as(
        "SELECT f.id, f.release_id, f.name, f.size, f.sha256, f.plugin, r.changelog, r.created_at \
         FROM tool_file f JOIN tool_release r ON r.id = f.release_id JOIN tool t ON t.id = f.tool_id \
         WHERE f.plugin IS NOT NULL ORDER BY t.position, t.id, r.id DESC, lower(f.name), f.id",
    )
    .fetch_all(db)
    .await?;
    let mut plugins: Vec<Value> = Vec::new();
    let mut at: HashMap<(String, String), usize> = HashMap::new();
    for row in &rows {
        let Some(p) = row.file.plugin() else { continue };
        // The newest release comes first and says what the plugin is.
        let index = *at.entry((p.app.clone(), p.id.clone())).or_insert_with(|| {
            plugins.push(json!({
                "app": p.app, "id": p.id, "name": p.name, "summary": p.summary, "author": p.author,
                "homepage": p.homepage, "versions": [],
            }));
            plugins.len() - 1
        });
        let mut file = json!({
            "url": format!("files/{}/{}", row.file.id, percent_encode(&row.file.name)),
            "sha256": row.file.sha256,
            "size": row.file.size,
        });
        if !p.python.is_empty() {
            file["python"] = json!(p.python);
            file["platform"] = json!(p.platform);
        }
        let Some(versions) = plugins[index]["versions"].as_array_mut() else { continue };
        if let Some(files) = versions
            .iter_mut()
            .find(|v| v["version"] == json!(p.version))
            .and_then(|v| v["files"].as_array_mut())
        {
            files.push(file);
            continue;
        }
        versions.push(json!({
            "version": p.version, "api": p.api, "min_app": p.min_app,
            "date": row.created_at.0.format("%Y-%m-%d").to_string(),
            "changes": row.changelog, "files": [file],
        }));
    }
    Ok(json!({"schema": 1, "name": name, "plugins": plugins}))
}

/// `urllib.parse.quote(s, safe='')`.
pub fn percent_encode(s: &str) -> String {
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

    fn names(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| (*s).to_owned()).collect()
    }

    fn system(python: &str, platform: &str) -> Result<(String, String), String> {
        Ok((python.to_owned(), platform.to_owned()))
    }

    #[test]
    fn what_a_plugin_is_compiled_for() {
        assert_eq!(made_for("one-1.0", &names(&["one/a.py"])), system("", ""));
        assert_eq!(made_for("one-1.0", &names(&["one/a.cp313-win_amd64.pyd"])), system("3.13", "win_amd64"));
        assert_eq!(
            made_for("one-1.0", &names(&["one/a.cpython-313-x86_64-linux-gnu.so"])),
            system("3.13", "linux_x86_64")
        );
        assert_eq!(made_for("one-1.0-cp312-macosx_arm64", &names(&["one/a.so"])), system("3.12", "macosx_arm64"));
        assert!(made_for("one-1.0", &names(&["one/a.pyd"])).is_err());
        assert!(made_for("one", &names(&["a.cp313-win_amd64.pyd", "b.cp312-win_amd64.pyd"])).is_err());
    }

    #[test]
    fn names_of_manifests() {
        assert_eq!(&MANIFEST.captures("nfoforge-plugin.toml").unwrap()[1], "nfoforge");
        assert_eq!(&MANIFEST.captures("one/other-plugin.toml").unwrap()[1], "other");
        assert!(MANIFEST.captures("one/two/nfoforge-plugin.toml").is_none());
        assert!(MANIFEST.captures("plugin.toml").is_none());
    }
}
