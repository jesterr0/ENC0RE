//! Process configuration from environment variables (`ENC0RE_*`).
//!
//! Same names and defaults as the Python core's `enc0re.config`, so one `.env`
//! and one compose file serve both while the rewrite is in progress.
//! Deployment-level settings only; group rules live in the database
//! (`crate::settings`).

use std::env;
use std::path::PathBuf;

use thiserror::Error;

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("{name}: {message}")]
    Invalid { name: &'static str, message: String },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DocsAccess {
    Public,
    Members,
}

#[derive(Clone, Debug)]
pub struct Config {
    pub database_url: String,
    /// TMDB-Service database, read-only. Empty: not configured yet.
    pub catalog_database_url: String,
    /// Empty disables browser setup.
    pub setup_token: String,
    pub session_cookie_name: String,
    pub session_days: i64,
    pub secure_cookies: bool,
    /// Built SvelteKit frontend. None disables static serving.
    pub frontend_dir: Option<PathBuf>,
    /// Serve the user guide at this path, such as `/docs`. None: not served.
    pub docs_path: Option<String>,
    pub docs_dir: PathBuf,
    pub docs_access: DocsAccess,
    pub media_dir: PathBuf,
    pub branding_site_name: String,
    pub branding_palette: String,
    pub branding_logo_file: String,
    pub branding_favicon_file: String,
    pub worker_poll_seconds: f64,
    pub log_level: String,
    pub log_db_level: String,
    /// Client addresses trusted to set X-Forwarded-For.
    pub forwarded_allow_ips: Vec<String>,
}

/// Paths the app itself answers; the guide can't live under them.
const RESERVED_PATHS: [&str; 3] = ["api", "media", "_app"];

impl Config {
    pub fn from_env() -> Result<Self, ConfigError> {
        // Like pydantic-settings: real environment variables win over `.env`.
        let _ = dotenvy::dotenv();

        let session_days = int("ENC0RE_SESSION_DAYS", 30)?;
        if session_days < 1 {
            return Err(invalid("ENC0RE_SESSION_DAYS", "must be at least 1"));
        }
        let worker_poll_seconds = float("ENC0RE_WORKER_POLL_SECONDS", 15.0)?;
        if worker_poll_seconds <= 0.0 {
            return Err(invalid("ENC0RE_WORKER_POLL_SECONDS", "must be greater than 0"));
        }
        let docs_access = match string("ENC0RE_DOCS_ACCESS", "public").as_str() {
            "public" => DocsAccess::Public,
            "members" => DocsAccess::Members,
            _ => return Err(invalid("ENC0RE_DOCS_ACCESS", "must be public or members")),
        };
        let log_db_level = string("ENC0RE_LOG_DB_LEVEL", "WARNING");
        if !matches!(log_db_level.as_str(), "INFO" | "WARNING" | "ERROR") {
            return Err(invalid("ENC0RE_LOG_DB_LEVEL", "must be INFO, WARNING or ERROR"));
        }

        Ok(Self {
            database_url: sqlx_url(&string(
                "ENC0RE_DATABASE_URL",
                "postgresql://postgres:postgres@localhost:5432/enc0re",
            )),
            catalog_database_url: sqlx_url(&string("ENC0RE_CATALOG_DATABASE_URL", "")),
            setup_token: string("ENC0RE_SETUP_TOKEN", ""),
            session_cookie_name: string("ENC0RE_SESSION_COOKIE_NAME", "enc0re_session"),
            session_days,
            secure_cookies: boolean("ENC0RE_SECURE_COOKIES", true)?,
            frontend_dir: path_or_none("ENC0RE_FRONTEND_DIR", "../frontend/build"),
            docs_path: docs_path(&string("ENC0RE_DOCS_PATH", ""))?,
            docs_dir: PathBuf::from(string("ENC0RE_DOCS_DIR", "../site")),
            docs_access,
            media_dir: PathBuf::from(string("ENC0RE_MEDIA_DIR", "../backend/media")),
            branding_site_name: string("ENC0RE_BRANDING_SITE_NAME", ""),
            branding_palette: string("ENC0RE_BRANDING_PALETTE", ""),
            branding_logo_file: string("ENC0RE_BRANDING_LOGO_FILE", ""),
            branding_favicon_file: string("ENC0RE_BRANDING_FAVICON_FILE", ""),
            worker_poll_seconds,
            log_level: string("ENC0RE_LOG_LEVEL", "INFO"),
            log_db_level,
            forwarded_allow_ips: string("ENC0RE_FORWARDED_ALLOW_IPS", "127.0.0.1")
                .split(',')
                .map(|s| s.trim().to_owned())
                .filter(|s| !s.is_empty())
                .collect(),
        })
    }
}

fn string(name: &str, default: &str) -> String {
    env::var(name).unwrap_or_else(|_| default.to_owned())
}

fn path_or_none(name: &str, default: &str) -> Option<PathBuf> {
    let value = string(name, default);
    (!value.is_empty()).then(|| PathBuf::from(value))
}

fn int(name: &'static str, default: i64) -> Result<i64, ConfigError> {
    match env::var(name) {
        Ok(v) => v.trim().parse().map_err(|_| invalid(name, "must be a whole number")),
        Err(_) => Ok(default),
    }
}

fn float(name: &'static str, default: f64) -> Result<f64, ConfigError> {
    match env::var(name) {
        Ok(v) => v.trim().parse().map_err(|_| invalid(name, "must be a number")),
        Err(_) => Ok(default),
    }
}

/// pydantic's boolean parsing: 1/0, true/false, yes/no, on/off, any case.
fn boolean(name: &'static str, default: bool) -> Result<bool, ConfigError> {
    match env::var(name) {
        Ok(v) => match v.trim().to_ascii_lowercase().as_str() {
            "1" | "true" | "yes" | "on" | "y" | "t" => Ok(true),
            "0" | "false" | "no" | "off" | "n" | "f" => Ok(false),
            _ => Err(invalid(name, "must be true or false")),
        },
        Err(_) => Ok(default),
    }
}

fn invalid(name: &'static str, message: &str) -> ConfigError {
    ConfigError::Invalid { name, message: message.to_owned() }
}

/// SQLAlchemy URLs carry a driver (`postgresql+psycopg://`); sqlx wants none.
fn sqlx_url(url: &str) -> String {
    match url.split_once("://") {
        Some((scheme, rest)) if scheme.starts_with("postgresql+") || scheme.starts_with("postgres+") => {
            format!("postgresql://{rest}")
        }
        _ => url.to_owned(),
    }
}

fn docs_path(value: &str) -> Result<Option<String>, ConfigError> {
    let path = value.trim().trim_end_matches('/');
    if path.is_empty() {
        return Ok(None);
    }
    let segments: Vec<&str> = path.split('/').collect();
    let well_formed = path.starts_with('/')
        && segments[1..].iter().all(|s| {
            !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
        });
    if !well_formed || RESERVED_PATHS.contains(&segments[1]) {
        return Err(invalid(
            "ENC0RE_DOCS_PATH",
            "must look like /docs: a path from the site root, of letters, digits, '-', '_' and \
             '.', not under /api, /media or /_app",
        ));
    }
    Ok(Some(path.to_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_sqlalchemy_driver() {
        assert_eq!(sqlx_url("postgresql+psycopg://u:p@h/db"), "postgresql://u:p@h/db");
        assert_eq!(sqlx_url("postgresql://u:p@h/db"), "postgresql://u:p@h/db");
        assert_eq!(sqlx_url(""), "");
    }

    #[test]
    fn docs_path_rules() {
        assert_eq!(docs_path("").unwrap(), None);
        assert_eq!(docs_path(" /docs/ ").unwrap().as_deref(), Some("/docs"));
        assert_eq!(docs_path("/help/v1.2").unwrap().as_deref(), Some("/help/v1.2"));
        assert!(docs_path("docs").is_err());
        assert!(docs_path("/api").is_err());
        assert!(docs_path("/media/x").is_err());
        assert!(docs_path("/a//b").is_err());
        assert!(docs_path("/a b").is_err());
    }
}

/// docs/operating/configuration.md lists every environment variable and
/// instance setting, with the defaults the code uses.
#[cfg(test)]
mod documented {
    use std::collections::{BTreeMap, BTreeSet};
    use std::fs;
    use std::path::{Path, PathBuf};

    use regex::Regex;

    fn root() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf()
    }

    fn read(path: &str) -> String {
        fs::read_to_string(root().join(path)).unwrap_or_else(|e| panic!("{path}: {e}"))
    }

    fn files(dir: &Path, ext: &str, out: &mut Vec<PathBuf>) {
        for entry in fs::read_dir(dir).unwrap().flatten() {
            let path = entry.path();
            if path.is_dir() {
                files(&path, ext, out);
            } else if path.extension().is_some_and(|e| e == ext) {
                out.push(path);
            }
        }
    }

    fn section(doc: &str, heading: &str) -> String {
        let start = doc.find(&format!("\n## {heading}\n")).unwrap_or_else(|| panic!("no section {heading}"));
        let rest = &doc[start + 1..];
        let end = rest.find("\n## ").unwrap_or(rest.len());
        rest[..end].to_owned()
    }

    /// First backticked name of each table row -> its second cell (the default).
    fn rows(text: &str) -> BTreeMap<String, String> {
        let row = Regex::new(r"(?m)^\| `([^`]+)` \| (.*?) \|").unwrap();
        row.captures_iter(text).map(|c| (c[1].to_owned(), c[2].to_owned())).collect()
    }

    fn used_variables() -> BTreeSet<String> {
        let mut names = BTreeSet::new();
        let literal = Regex::new(r#""(ENC0RE_[A-Z0-9_]+)""#).unwrap();
        let mut rust = Vec::new();
        files(&root().join("core/src"), "rs", &mut rust);
        for path in rust {
            names.extend(literal.captures_iter(&fs::read_to_string(path).unwrap()).map(|c| c[1].to_owned()));
        }
        let env_read = Regex::new(r#"(?:environ(?:\.get\(|\[)|getenv\()\s*["'](ENC0RE_[A-Z0-9_]+)"#).unwrap();
        for dir in ["scripts", "parity/tests"] {
            let mut py = Vec::new();
            files(&root().join(dir), "py", &mut py);
            for path in py {
                names.extend(env_read.captures_iter(&fs::read_to_string(path).unwrap()).map(|c| c[1].to_owned()));
            }
        }
        let compose = Regex::new(r"\$\{([A-Z][A-Z0-9_]*)").unwrap();
        for file in ["compose.yaml", "deploy/compose.shared-catalog.yaml"] {
            names.extend(compose.captures_iter(&read(file)).map(|c| c[1].to_owned()));
        }
        let script = Regex::new(r"\$\{?(ENC0RE_[A-Z0-9_]+)").unwrap();
        names.extend(script.captures_iter(&read("deploy/tmdb-readonly-role.sh")).map(|c| c[1].to_owned()));
        let arg = Regex::new(r"(?m)^ARG (ENC0RE_[A-Z0-9_]+)").unwrap();
        names.extend(arg.captures_iter(&read("Dockerfile")).map(|c| c[1].to_owned()));
        let example = Regex::new(r"(?m)^#?\s*([A-Z][A-Z0-9_]*)=").unwrap();
        names.extend(example.captures_iter(&read(".env.example")).map(|c| c[1].to_owned()));
        names
    }

    fn env_rows() -> BTreeMap<String, String> {
        rows(&section(&read("docs/operating/configuration.md"), "Environment variables"))
    }

    #[test]
    fn every_variable_is_documented_and_every_documented_one_is_used() {
        let documented: BTreeSet<String> = env_rows().into_keys().collect();
        let used = used_variables();
        let missing: Vec<_> = used.difference(&documented).collect();
        assert!(missing.is_empty(), "add to docs/operating/configuration.md: {missing:?}");
        let stale: Vec<_> = documented.difference(&used).collect();
        assert!(stale.is_empty(), "documented but not used: {stale:?}");
    }

    #[test]
    fn variable_defaults_match_the_code() {
        // Defaults that depend on where the code runs; the doc explains them in words.
        let paths = ["ENC0RE_FRONTEND_DIR", "ENC0RE_MEDIA_DIR", "ENC0RE_DOCS_DIR"];
        let read_default = Regex::new(
            r#"(?:string|int|float|boolean|path_or_none)\(\s*"(ENC0RE_[A-Z0-9_]+)",\s*([^)]*?),?\s*\)"#,
        )
        .unwrap();
        let rows = env_rows();
        let source = read("core/src/config.rs");
        let mut seen = 0;
        for c in read_default.captures_iter(&source) {
            let (name, raw) = (&c[1], c[2].trim());
            if paths.contains(&name) {
                continue;
            }
            let value = raw.trim_matches('"');
            let want = match value {
                "" => "(empty)".to_owned(),
                v => format!("`{}`", v.strip_suffix(".0").unwrap_or(v)),
            };
            assert_eq!(rows.get(name), Some(&want), "{name}");
            seen += 1;
        }
        assert!(seen >= 10, "found only {seen} defaults; is the pattern right?");
    }

    #[test]
    fn every_setting_is_documented_with_its_default() {
        let rows = rows(&section(&read("docs/operating/configuration.md"), "Instance settings"));
        let key = Regex::new(r#"(?m)^\s*"([a-z_]+\.[a-z_]+)" =>"#).unwrap();
        let keys: BTreeSet<String> =
            key.captures_iter(&read("core/src/settings.rs")).map(|c| c[1].to_owned()).collect();
        assert_eq!(rows.keys().cloned().collect::<BTreeSet<_>>(), keys);
        for (key, cell) in &rows {
            let default = crate::settings::default(key).unwrap();
            let documented: serde_json::Value =
                serde_json::from_str(cell.trim_matches('`')).unwrap_or_else(|e| panic!("{key}: {cell}: {e}"));
            assert_eq!(default, documented, "{key}");
        }
    }
}
