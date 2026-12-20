//! Member labels (the Python core's `enc0re.labels`, docs/scope/member-labels.md).
//!
//! Managers define labels (name, colour, optional icon from a fixed Lucide
//! list) and assign several per member. They show next to usernames; a label
//! can colour the name, and a label can be hidden from members. Labels never
//! grant access; "policy" labels (forum moderator, contribution exempt or
//! minimum) are admin-only.

use std::collections::{BTreeMap, HashMap};
use std::str::FromStr;

use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};
use unicode_normalization::UnicodeNormalization;

use crate::time::Ts;
use crate::web::pyval::py_repr;

pub const MAX_LABELS: i64 = 32;
pub const MAX_PER_MEMBER: usize = 8;

/// Lucide icon names; the frontend maps the same names in `labelIcons.ts`.
pub const ICONS: &[&str] = &[
    "award", "badge-check", "ban", "bookmark", "bot", "bug", "camera", "captions", "circle-pause", "clapperboard",
    "clock", "coffee", "crown", "eye", "film", "flag", "flame", "gem", "ghost", "globe", "graduation-cap", "hammer",
    "hand-heart", "headphones", "heart", "hourglass", "languages", "leaf", "medal", "moon", "palette", "pen-tool",
    "rocket", "scissors", "shield", "shield-check", "snowflake", "sparkles", "star", "sun", "trophy", "tv",
    "user-check", "user-x", "users", "wrench", "zap",
];

/// A refusal: (status, message), answered as `{"detail": message}`.
#[derive(Debug)]
pub struct LabelError(pub u16, pub String);

impl LabelError {
    fn new(status: u16, message: impl Into<String>) -> Self {
        Self(status, message.into())
    }
}

#[derive(Clone, Debug, FromRow)]
pub struct Label {
    pub id: i64,
    pub slug: String,
    pub name: String,
    pub color: String,
    pub icon: Option<String>,
    pub colors_name: bool,
    pub visible: bool,
    pub position: i32,
    /// numeric(10,2), read as a float (as `float(Decimal)` would).
    pub min_points: Option<f64>,
    pub exempt: bool,
    pub forum_moderator: bool,
}

pub const LABEL_COLUMNS: &str =
    "id, slug, name, color, icon, colors_name, visible, position, min_points::float8 AS min_points, exempt, forum_moderator";

impl Label {
    /// Forum moderator, contribution exempt or a minimum: admins only.
    pub fn is_policy(&self) -> bool {
        self.forum_moderator || self.exempt || self.min_points.is_some()
    }

    pub async fn by_id(db: &mut PgConnection, id: i64) -> sqlx::Result<Option<Label>> {
        sqlx::query_as(&format!("SELECT {LABEL_COLUMNS} FROM member_label WHERE id = $1"))
            .bind(id)
            .fetch_optional(db)
            .await
    }
}

/// One of a member's labels, with who added it and when (managers).
#[derive(Clone, Debug, Serialize, FromRow)]
pub struct Assignment {
    pub label_id: i64,
    pub assigned_by: Option<String>,
    pub assigned_at: Ts,
}

pub fn slugify(name: &str) -> String {
    let ascii: String = name.nfkd().filter(char::is_ascii).collect::<String>().to_lowercase();
    let mut out = String::new();
    let mut dash = false;
    for c in ascii.chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() {
            out.push(c);
            dash = false;
        } else if !dash {
            out.push('-');
            dash = true;
        }
    }
    let trimmed: String = out.trim_matches('-').chars().take(32).collect();
    if trimmed.is_empty() { "label".into() } else { trimmed }
}

async fn unique_slug(db: &mut PgConnection, name: &str, label_id: Option<i64>) -> sqlx::Result<String> {
    let base = slugify(name);
    let taken: Vec<String> = sqlx::query_scalar("SELECT slug FROM member_label WHERE slug LIKE $1 || '%' AND id <> $2")
        .bind(&base)
        .bind(label_id.unwrap_or(0))
        .fetch_all(db)
        .await?;
    let (mut slug, mut n) = (base.clone(), 2);
    while taken.contains(&slug) {
        slug = format!("{base}-{n}");
        n += 1;
    }
    Ok(slug)
}

pub async fn labels(db: &mut PgConnection, include_hidden: bool) -> sqlx::Result<Vec<Label>> {
    let filter = if include_hidden { "" } else { "WHERE visible" };
    sqlx::query_as(&format!("SELECT {LABEL_COLUMNS} FROM member_label {filter} ORDER BY position, id"))
        .fetch_all(db)
        .await
}

pub async fn member_counts(db: &mut PgConnection) -> sqlx::Result<HashMap<i64, i64>> {
    let rows: Vec<(i64, i64)> = sqlx::query_as("SELECT label_id, count(*) FROM member_label_assignment GROUP BY label_id")
        .fetch_all(db)
        .await?;
    Ok(rows.into_iter().collect())
}

/// Username → label IDs in display order, for members with at least one label.
pub async fn username_map(db: &mut PgConnection, include_hidden: bool) -> sqlx::Result<BTreeMap<String, Vec<i64>>> {
    let filter = if include_hidden { "" } else { "WHERE l.visible" };
    let rows: Vec<(String, i64)> = sqlx::query_as(&format!(
        "SELECT u.username, l.id FROM app_user u JOIN member_label_assignment a ON a.user_id = u.id \
         JOIN member_label l ON l.id = a.label_id {filter} ORDER BY u.username, l.position, l.id"
    ))
    .fetch_all(db)
    .await?;
    let mut out: BTreeMap<String, Vec<i64>> = BTreeMap::new();
    for (username, id) in rows {
        out.entry(username).or_default().push(id);
    }
    Ok(out)
}

/// User ID → assignments with who added them, in display order (managers).
pub async fn assignments(db: &mut PgConnection, user_id: Option<i64>) -> sqlx::Result<HashMap<i64, Vec<Assignment>>> {
    let rows: Vec<(i64, i64, Option<String>, Ts)> = sqlx::query_as(
        "SELECT a.user_id, a.label_id, actor.username, a.assigned_at FROM member_label_assignment a \
         JOIN member_label l ON l.id = a.label_id LEFT JOIN app_user actor ON actor.id = a.assigned_by \
         WHERE $1::bigint IS NULL OR a.user_id = $1 ORDER BY l.position, l.id",
    )
    .bind(user_id)
    .fetch_all(db)
    .await?;
    let mut out: HashMap<i64, Vec<Assignment>> = HashMap::new();
    for (user, label_id, assigned_by, assigned_at) in rows {
        out.entry(user).or_default().push(Assignment { label_id, assigned_by, assigned_at });
    }
    Ok(out)
}

pub async fn member_labels(db: &mut PgConnection, user_id: i64, include_hidden: bool) -> sqlx::Result<Vec<Label>> {
    let filter = if include_hidden { "" } else { "AND visible" };
    sqlx::query_as(&format!(
        "SELECT {LABEL_COLUMNS} FROM member_label WHERE id IN \
         (SELECT label_id FROM member_label_assignment WHERE user_id = $1) {filter} ORDER BY position, id"
    ))
    .bind(user_id)
    .fetch_all(db)
    .await
}

// ---------------------------------------------------------------- definitions

/// Python's `" ".join(name.split())`.
fn squash(name: &str) -> String {
    name.split_whitespace().collect::<Vec<_>>().join(" ")
}

async fn check_name(db: &mut PgConnection, name: &str, label_id: Option<i64>) -> Result<String, LabelError> {
    let name = squash(name);
    if !(1..=32).contains(&name.chars().count()) {
        return Err(LabelError::new(422, "A label name has 1 to 32 characters."));
    }
    let clash: Option<i64> = sqlx::query_scalar("SELECT id FROM member_label WHERE lower(name) = lower($1) AND id <> $2")
        .bind(&name)
        .bind(label_id.unwrap_or(0))
        .fetch_optional(db)
        .await
        .map_err(db_error)?;
    if clash.is_some() {
        return Err(LabelError::new(409, format!("A label named {} already exists.", py_repr(&name))));
    }
    Ok(name)
}

fn check_color(value: &str) -> Result<String, LabelError> {
    let ok = value.len() == 7 && value.starts_with('#') && value[1..].bytes().all(|b| b.is_ascii_hexdigit());
    if !ok {
        return Err(LabelError::new(422, "A colour is #rrggbb."));
    }
    Ok(value.to_lowercase())
}

fn check_icon(value: Option<&str>) -> Result<Option<String>, LabelError> {
    match value {
        None | Some("") => Ok(None),
        Some(v) if ICONS.contains(&v) => Ok(Some(v.to_owned())),
        Some(v) => Err(LabelError::new(422, format!("Unknown icon {}.", py_repr(v)))),
    }
}

/// `Decimal(str(value)).quantize(Decimal("0.01"))`, as text for a numeric column.
fn check_min_points(value: Option<f64>) -> Result<Option<String>, LabelError> {
    let Some(v) = value else { return Ok(None) };
    let refused = || LabelError::new(422, "A minimum is between 0 and 99,999,999.");
    if v < 0.0 || v >= 100_000_000.0 || !v.is_finite() {
        return Err(refused());
    }
    let d = Decimal::from_str(&format!("{v}")).map_err(|_| refused())?;
    Ok(Some(d.round_dp_with_strategy(2, RoundingStrategy::MidpointNearestEven).to_string()))
}

fn db_error(e: sqlx::Error) -> LabelError {
    tracing::error!("labels: {e}");
    LabelError::new(500, "Internal Server Error")
}

/// Serialise label changes (creates past the limit, renames, assignments).
pub async fn lock_labels(db: &mut PgConnection) -> sqlx::Result<()> {
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(0x6C61_6265_i64).execute(db).await?;
    Ok(())
}

#[derive(Debug, Default)]
pub struct LabelFields {
    pub name: Option<String>,
    pub color: Option<String>,
    /// Some(None) clears.
    pub icon: Option<Option<String>>,
    pub colors_name: Option<bool>,
    pub visible: Option<bool>,
    /// Some(None) clears.
    pub min_points: Option<Option<f64>>,
    pub exempt: Option<bool>,
    pub forum_moderator: Option<bool>,
}

pub async fn create_label(db: &mut PgConnection, f: &LabelFields) -> Result<Label, LabelError> {
    lock_labels(db).await.map_err(db_error)?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM member_label").fetch_one(&mut *db).await.map_err(db_error)?;
    if count >= MAX_LABELS {
        return Err(LabelError::new(409, format!("A site has at most {MAX_LABELS} labels.")));
    }
    let name = check_name(db, f.name.as_deref().unwrap_or(""), None).await?;
    let slug = unique_slug(db, &name, None).await.map_err(db_error)?;
    let color = check_color(f.color.as_deref().unwrap_or(""))?;
    let icon = check_icon(f.icon.clone().flatten().as_deref())?;
    let min_points = check_min_points(f.min_points.flatten())?;
    sqlx::query_as(&format!(
        "INSERT INTO member_label (name, slug, color, icon, colors_name, visible, position, min_points, exempt, \
         forum_moderator) VALUES ($1, $2, $3, $4, $5, $6, \
         (SELECT coalesce(max(position), 0) + 1 FROM member_label), $7::numeric, $8, $9) RETURNING {LABEL_COLUMNS}"
    ))
    .bind(name)
    .bind(slug)
    .bind(color)
    .bind(icon)
    .bind(f.colors_name.unwrap_or(false))
    .bind(f.visible.unwrap_or(true))
    .bind(min_points)
    .bind(f.exempt.unwrap_or(false))
    .bind(f.forum_moderator.unwrap_or(false))
    .fetch_one(db)
    .await
    .map_err(db_error)
}

/// Change the given fields; renaming or recolouring keeps every assignment.
pub async fn update_label(db: &mut PgConnection, label: &Label, f: &LabelFields) -> Result<Label, LabelError> {
    let mut name = label.name.clone();
    let mut slug = label.slug.clone();
    if let Some(n) = &f.name {
        name = check_name(db, n, Some(label.id)).await?;
        slug = unique_slug(db, &name, Some(label.id)).await.map_err(db_error)?;
    }
    let color = match &f.color {
        Some(c) => check_color(c)?,
        None => label.color.clone(),
    };
    let icon = match &f.icon {
        Some(i) => check_icon(i.as_deref())?,
        None => label.icon.clone(),
    };
    let min_points = match f.min_points {
        Some(m) => check_min_points(m)?,
        None => label.min_points.map(|v| format!("{v}")),
    };
    sqlx::query_as(&format!(
        "UPDATE member_label SET name = $2, slug = $3, color = $4, icon = $5, colors_name = $6, visible = $7, \
         exempt = $8, forum_moderator = $9, min_points = CASE WHEN $10 THEN $11::numeric ELSE min_points END \
         WHERE id = $1 RETURNING {LABEL_COLUMNS}"
    ))
    .bind(label.id)
    .bind(name)
    .bind(slug)
    .bind(color)
    .bind(icon)
    .bind(f.colors_name.unwrap_or(label.colors_name))
    .bind(f.visible.unwrap_or(label.visible))
    .bind(f.exempt.unwrap_or(label.exempt))
    .bind(f.forum_moderator.unwrap_or(label.forum_moderator))
    .bind(f.min_points.is_some())
    .bind(min_points)
    .fetch_one(db)
    .await
    .map_err(db_error)
}

/// Set the display order. `ids` must name every label once.
pub async fn reorder(db: &mut PgConnection, ids: &[i64]) -> Result<(), LabelError> {
    let mut current: Vec<i64> =
        sqlx::query_scalar("SELECT id FROM member_label FOR UPDATE").fetch_all(&mut *db).await.map_err(db_error)?;
    let mut wanted = ids.to_vec();
    wanted.sort_unstable();
    let unique = wanted.windows(2).all(|w| w[0] != w[1]);
    wanted.dedup();
    current.sort_unstable();
    if !unique || wanted != current {
        return Err(LabelError::new(422, "Send every label's ID once, in the new order."));
    }
    sqlx::query(
        "UPDATE member_label l SET position = o.n FROM unnest($1::bigint[]) WITH ORDINALITY AS o(id, n) WHERE l.id = o.id",
    )
    .bind(ids)
    .execute(db)
    .await
    .map_err(db_error)?;
    Ok(())
}

// ---------------------------------------------------------------- assignment

/// Make `label_ids` the member's labels. Kept ones keep who added them and when.
pub async fn set_member_labels(db: &mut PgConnection, user_id: i64, label_ids: &[i64], actor_id: i64) -> Result<(), LabelError> {
    let mut wanted = label_ids.to_vec();
    wanted.sort_unstable();
    wanted.dedup();
    if wanted.len() > MAX_PER_MEMBER {
        return Err(LabelError::new(422, format!("A member has at most {MAX_PER_MEMBER} labels.")));
    }
    let known: i64 = sqlx::query_scalar("SELECT count(*) FROM member_label WHERE id = ANY($1)")
        .bind(&wanted)
        .fetch_one(&mut *db)
        .await
        .map_err(db_error)?;
    if known as usize != wanted.len() {
        return Err(LabelError::new(422, "Unknown label."));
    }
    // Lock the member's row so two managers editing at once can't pass the limit together.
    sqlx::query("SELECT id FROM app_user WHERE id = $1 FOR UPDATE").bind(user_id).execute(&mut *db).await.map_err(db_error)?;
    sqlx::query("DELETE FROM member_label_assignment WHERE user_id = $1 AND NOT (label_id = ANY($2))")
        .bind(user_id)
        .bind(&wanted)
        .execute(&mut *db)
        .await
        .map_err(db_error)?;
    sqlx::query(
        "INSERT INTO member_label_assignment (user_id, label_id, assigned_by) SELECT $1, id, $3 FROM unnest($2::bigint[]) id \
         ON CONFLICT DO NOTHING",
    )
    .bind(user_id)
    .bind(&wanted)
    .bind(actor_id)
    .execute(db)
    .await
    .map_err(db_error)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slugs_like_python() {
        assert_eq!(slugify("Encoder of the Month"), "encoder-of-the-month");
        assert_eq!(slugify("Café  Crème!"), "cafe-creme");
        assert_eq!(slugify("日本"), "label");
        assert_eq!(slugify("--a--"), "a");
        assert_eq!(slugify(&"ab ".repeat(20)), "ab-ab-ab-ab-ab-ab-ab-ab-ab-ab-ab");
    }

    #[test]
    fn minimums_round_half_even() {
        assert_eq!(check_min_points(Some(0.125)).unwrap().as_deref(), Some("0.12"));
        assert_eq!(check_min_points(Some(5.0)).unwrap().as_deref(), Some("5"));
        assert!(check_min_points(Some(1e8)).is_err());
        assert!(check_min_points(Some(-0.01)).is_err());
    }

    /// frontend/src/lib/labelIcons.ts draws exactly the icons the core accepts.
    #[test]
    fn frontend_icon_map_matches() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../frontend/src/lib/labelIcons.ts");
        let text = std::fs::read_to_string(path).unwrap();
        let entry = regex::Regex::new(r"(?m)^\t'([a-z0-9-]+)':").unwrap();
        let mut frontend: Vec<&str> = entry.captures_iter(&text).map(|c| c.get(1).unwrap().as_str()).collect();
        let mut core = ICONS.to_vec();
        frontend.sort_unstable();
        core.sort_unstable();
        assert_eq!(frontend, core);
    }
}
