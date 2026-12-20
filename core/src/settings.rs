//! Instance settings with defaults (the Python core's `enc0re.settings`).
//!
//! Every key the application reads must have a default here. A stored value
//! overrides it; a missing row means "use the default". A stored JSON null is a
//! real value (such as "no claim limit"), so lookups test for the row.

use serde_json::{json, Value};
use sqlx::PgExecutor;

/// The default for `key`, or None for a key the core doesn't know.
pub fn default(key: &str) -> Option<Value> {
    Some(match key {
        "group.name" => json!(""),
        "claims.scopes" => json!(["movie", "season"]),
        "claims.manual_completion_role" => json!("manager"),
        "claims.active_limit" => Value::Null,
        "claims.existing_release_rule" => json!("warn"),
        "claims.lifetime_days" => Value::Null,
        "claims.reminder_days" => json!(3),
        "catalog.refresh_interval_hours" => json!(6),
        "matching.group_tags" => json!([]),
        "matching.untagged" => json!("review"),
        "matching.tolerance_hours" => json!(0),
        "branding.site_name" => Value::Null,
        "branding.palette" => Value::Null,
        "branding.logo" => Value::Null,
        "branding.favicon" => Value::Null,
        "branding.background" => Value::Null,
        "branding.default_scheme" => Value::Null,
        "branding.default_theme" => Value::Null,
        "branding.site_css" => json!(""),
        "branding.personal_css" => json!(true),
        "branding.assets" => json!([]),
        "branding.seasonal" => json!("off"),
        "contribution.enabled" => json!(false),
        "contribution.window_days" => json!(42),
        "contribution.rules" => {
            json!([{"label": "Default", "match": {}, "movie": 1.0, "episode": 0.5}])
        }
        "contribution.round_up_seasons" => json!(false),
        "contribution.minimum" => Value::Null,
        "contribution.grace_days" => json!(42),
        "contribution.warning_days" => json!(14),
        "tools.enabled" => json!(false),
        "tools.acknowledgments" => json!(true),
        "forum.enabled" => json!(false),
        "requests.strip" => json!(true),
        "nav.hidden" => json!([]),
        "auth.require_two_factor" => json!("off"),
        "ops.points_report" => Value::Null,
        "ops.points_report_last" => Value::Null,
        "logs.retention_days" => json!(14),
        "logs.max_rows" => json!(50000),
        _ => return None,
    })
}

/// Header links a manager can hide from members (`nav.hidden`).
pub const NAV_ITEMS: &[&str] = &[
    "suggestions",
    "requests",
    "history",
    "contribution",
    "releases",
    "stats",
    "forum",
    "lists",
    "tools",
    "docs",
];

pub const SCOPES: &[&str] = &["movie", "season"];

/// The claim scope of a catalog media type.
pub fn media_type_scope(media_type: &str) -> Option<&'static str> {
    match media_type {
        "movie" => Some("movie"),
        "tv" => Some("season"),
        _ => None,
    }
}

fn known(key: &str) -> Value {
    default(key).unwrap_or_else(|| panic!("unknown setting {key:?}"))
}

pub async fn get<'e>(db: impl PgExecutor<'e>, key: &str) -> sqlx::Result<Value> {
    let fallback = known(key);
    let stored: Option<Value> =
        sqlx::query_scalar("SELECT value FROM instance_setting WHERE key = $1")
            .bind(key)
            .fetch_optional(db)
            .await?;
    Ok(stored.unwrap_or(fallback))
}

pub async fn get_bool<'e>(db: impl PgExecutor<'e>, key: &str) -> sqlx::Result<bool> {
    Ok(truthy(&get(db, key).await?))
}

pub async fn get_str<'e>(db: impl PgExecutor<'e>, key: &str) -> sqlx::Result<String> {
    Ok(match get(db, key).await? {
        Value::String(s) => s,
        _ => String::new(),
    })
}

pub async fn set<'e>(
    db: impl PgExecutor<'e>,
    key: &str,
    value: &Value,
    actor_id: Option<i64>,
) -> sqlx::Result<()> {
    known(key);
    sqlx::query(
        "INSERT INTO instance_setting (key, value, updated_by_id) VALUES ($1, $2, $3) \
         ON CONFLICT (key) DO UPDATE \
         SET value = EXCLUDED.value, updated_by_id = EXCLUDED.updated_by_id, updated_at = now()",
    )
    .bind(key)
    .bind(value)
    .bind(actor_id)
    .execute(db)
    .await?;
    Ok(())
}

pub async fn nav_hidden<'e>(db: impl PgExecutor<'e>) -> sqlx::Result<Vec<String>> {
    Ok(string_list(&get(db, "nav.hidden").await?)
        .into_iter()
        .filter(|k| NAV_ITEMS.contains(&k.as_str()))
        .collect())
}

pub async fn enabled_scopes<'e>(db: impl PgExecutor<'e>) -> sqlx::Result<Vec<String>> {
    Ok(string_list(&get(db, "claims.scopes").await?)
        .into_iter()
        .filter(|s| SCOPES.contains(&s.as_str()))
        .collect())
}

/// Python truthiness of a JSON value, which several settings rely on.
pub fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn string_list(value: &Value) -> Vec<String> {
    value
        .as_array()
        .map(|items| items.iter().filter_map(|v| v.as_str().map(str::to_owned)).collect())
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_nav_item_and_scope_is_plain() {
        assert!(NAV_ITEMS.iter().all(|k| k.chars().all(|c| c.is_ascii_lowercase())));
        assert_eq!(media_type_scope("tv"), Some("season"));
        assert_eq!(media_type_scope("person"), None);
    }

    #[test]
    fn truthiness_matches_python() {
        assert!(!truthy(&Value::Null));
        assert!(!truthy(&json!(0)));
        assert!(!truthy(&json!("")));
        assert!(!truthy(&json!([])));
        assert!(truthy(&json!(0.5)));
        assert!(truthy(&json!(["x"])));
    }

    #[test]
    fn unknown_keys_have_no_default() {
        assert!(default("group.name").is_some());
        assert!(default("no.such.key").is_none());
    }
}
