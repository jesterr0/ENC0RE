//! Manager activity log (the Python core's `enc0re.activity`,
//! docs/scope/activity-log.md).
//!
//! `record` adds an entry in the caller's transaction, so an action that rolls
//! back leaves none. Every action key is listed in `ACTIONS` with its area and
//! a sentence; `{target}` in the sentence is where the page puts the target's
//! name. Long text is recorded as `{field: null}` (decision 4); secrets never
//! go into details.

use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::claiming::Claim;
use crate::models::User;

pub const PAGE_SIZE: i64 = 50;

/// (action, area, sentence).
pub const ACTIONS: &[(&str, &str, &str)] = &[
    ("settings.group", "settings", "changed the group settings"),
    ("settings.variant_profile", "settings", "applied variant profile {target}"),
    ("settings.branding", "settings", "changed the branding"),
    ("settings.branding_image", "settings", "changed the {target}"),
    ("settings.points_report", "settings", "changed the weekly points report"),
    ("settings.logs_config", "settings", "changed how long log entries are kept"),
    ("settings.theming", "settings", "changed the theme settings"),
    ("settings.theme_created", "settings", "added theme {target}"),
    ("settings.theme_edited", "settings", "edited theme {target}"),
    ("settings.theme_deleted", "settings", "deleted theme {target}"),
    ("settings.asset_uploaded", "settings", "uploaded file {target}"),
    ("settings.asset_deleted", "settings", "deleted file {target}"),
    ("settings.catalog_refresh", "settings", "asked for a catalog refresh"),
    ("settings.core_task_requested", "settings", "requested a core worker task"),
    ("settings.contribution", "settings", "changed the contribution settings"),
    ("settings.tools", "settings", "changed the Tools settings"),
    ("settings.forum", "settings", "changed the forum settings"),
    ("settings.requests", "settings", "changed the request settings"),
    ("member.invited", "members", "created an invite link {target}"),
    ("member.invite_revoked", "members", "revoked invite link {target}"),
    ("member.password_reset", "members", "reset the password for {target}"),
    ("member.password_changed", "members", "changed their password"),
    ("member.reset_link", "members", "issued a password reset link for {target}"),
    ("member.reset_request_dismissed", "members", "dismissed the password reset request of {target}"),
    ("member.admin_created", "members", "created Admin account {target}"),
    ("member.imported", "members", "imported account {target}"),
    ("member.username_changed", "members", "renamed {target}"),
    ("member.email_changed", "members", "updated the contact email for {target}"),
    ("member.role_changed", "members", "changed the role of {target}"),
    ("member.deactivated", "members", "deactivated {target}"),
    ("member.reactivated", "members", "reactivated {target}"),
    ("member.avatar_removed", "members", "removed the avatar of {target}"),
    ("member.labels_set", "members", "changed the labels of {target}"),
    ("member.token_revoked", "members", "revoked an API token of {target}"),
    ("member.two_factor_reset", "members", "reset the two-factor login of {target}"),
    ("label.created", "labels", "added label {target}"),
    ("label.edited", "labels", "edited label {target}"),
    ("label.deleted", "labels", "deleted label {target}"),
    ("label.reordered", "labels", "reordered the labels"),
    ("claim.extended", "claims", "extended claim {target}"),
    ("claim.canceled", "claims", "cancelled claim {target}"),
    ("claim.completed", "claims", "completed claim {target} by hand"),
    ("claim.completion_declined", "claims", "declined completion of claim {target}"),
    ("claim.edited", "claims", "edited claim {target}"),
    ("claim.deleted", "claims", "deleted claim {target}"),
    ("sighting.dismissed", "releases", "dismissed sighting {target}"),
    ("sighting.confirmed", "releases", "confirmed sighting {target}"),
    ("sighting.resolved", "releases", "resolved sighting {target}"),
    ("sighting.resolution_cleared", "releases", "cleared the resolution of sighting {target}"),
    ("sighting.rematched", "releases", "matched sighting {target} again"),
    ("sighting.bulk_dismissed", "releases", "dismissed {target}"),
    ("sighting.bulk_rematched", "releases", "matched {target} again"),
    ("sighting.bulk_resolved", "releases", "resolved {target}"),
    ("request.title_set", "releases", "set the title of request {target}"),
    ("request.dismissed", "releases", "dismissed request {target}"),
    ("delivery.retried", "releases", "retried delivery {target}"),
    ("source.created", "sources", "added source {target}"),
    ("source.edited", "sources", "edited source {target}"),
    ("source.token_rotated", "sources", "rotated the token of source {target}"),
    ("source.job_requested", "sources", "queued a job for source {target}"),
    ("consumer.created", "sources", "added consumer {target}"),
    ("consumer.edited", "sources", "edited consumer {target}"),
    ("consumer.token_rotated", "sources", "rotated the token of consumer {target}"),
    ("consumer.deleted", "sources", "deleted consumer {target}"),
    ("block.set", "blocks", "blocked {target}"),
    ("block.edited", "blocks", "edited the block on {target}"),
    ("block.removed", "blocks", "unblocked {target}"),
    ("contribution.adjusted", "contribution", "adjusted the points of {target}"),
    ("contribution.value_set", "contribution", "set a contribution value for {target}"),
    ("contribution.recomputed", "contribution", "recomputed the points of {target}"),
    ("contribution.imported", "contribution", "imported the points of {target}"),
    ("tool.created", "tools", "added tool {target}"),
    ("tool.edited", "tools", "edited tool {target}"),
    ("tool.deleted", "tools", "deleted tool {target}"),
    ("tool.reordered", "tools", "reordered the tools"),
    ("tool.release_published", "tools", "published release {target}"),
    ("tool.release_edited", "tools", "edited release {target}"),
    ("tool.release_deleted", "tools", "deleted release {target}"),
    ("forum.category_created", "forum", "added forum category {target}"),
    ("forum.category_edited", "forum", "edited forum category {target}"),
    ("forum.category_deleted", "forum", "deleted forum category {target}"),
    ("forum.categories_reordered", "forum", "reordered the forum categories"),
    ("forum.topic_moderated", "forum", "moderated topic {target}"),
    ("forum.topic_deleted", "forum", "deleted topic {target}"),
    ("forum.post_edited", "forum", "edited a post in {target}"),
    ("forum.post_removed", "forum", "removed a post in {target}"),
    ("forum.post_restored", "forum", "restored a post in {target}"),
];

pub const AREAS: &[(&str, &str)] = &[
    ("settings", "Settings"),
    ("members", "Members"),
    ("labels", "Member labels"),
    ("claims", "Claims"),
    ("releases", "Releases"),
    ("sources", "Sources"),
    ("blocks", "Blocked titles"),
    ("contribution", "Contribution"),
    ("tools", "Tools"),
    ("forum", "Forum"),
];

/// Target types; the frontend builds each one's link.
pub const TARGET_TYPES: &[&str] = &[
    "site",
    "member",
    "invite",
    "label",
    "claim",
    "sighting",
    "request",
    "delivery",
    "source",
    "consumer",
    "movie",
    "tv",
    "theme",
    "asset",
    "tool",
    "tool_release",
    "forum_category",
    "forum_topic",
    "contribution_entry",
];

/// What an entry is about: (type, id, label).
#[derive(Clone, Debug)]
pub struct Target {
    pub kind: &'static str,
    pub id: Option<i64>,
    pub label: String,
}

impl Target {
    pub fn site() -> Self {
        Self { kind: "site", id: None, label: String::new() }
    }

    pub fn member(user: &User) -> Self {
        Self { kind: "member", id: Some(user.id), label: user.username.clone() }
    }

    pub fn new(kind: &'static str, id: Option<i64>, label: impl Into<String>) -> Self {
        Self { kind, id, label: label.into() }
    }
}

pub fn area_of(action: &str) -> Option<&'static str> {
    ACTIONS.iter().find(|(key, _, _)| *key == action).map(|(_, area, _)| *area)
}

/// Add an entry in the caller's transaction. Null details are left out.
pub async fn record(
    db: &mut PgConnection,
    actor: Option<&User>,
    action: &str,
    target: Target,
    details: Map<String, Value>,
) -> sqlx::Result<()> {
    assert!(area_of(action).is_some(), "unknown activity action {action:?}");
    assert!(TARGET_TYPES.contains(&target.kind), "unknown activity target type {:?}", target.kind);
    let details: Map<String, Value> = details.into_iter().filter(|(_, v)| !v.is_null()).collect();
    sqlx::query(
        "INSERT INTO activity_entry \
         (actor_id, actor_name, action, target_type, target_id, target_label, details) \
         VALUES ($1, $2, $3, $4, $5, $6, $7)",
    )
    .bind(actor.map(|a| a.id))
    .bind(actor.map_or("Server operator", |a| a.username.as_str()))
    .bind(action)
    .bind(target.kind)
    .bind(target.id)
    .bind(&target.label)
    .bind(Value::Object(details))
    .execute(db)
    .await?;
    Ok(())
}

/// `record` with no details.
pub async fn record_plain(
    db: &mut PgConnection,
    actor: Option<&User>,
    action: &str,
    target: Target,
) -> sqlx::Result<()> {
    record(db, actor, action, target, Map::new()).await
}

/// The fields that differ: `[before, after]`, or null for long text.
pub fn changes(before: &Map<String, Value>, after: &Map<String, Value>, long: &[&str]) -> Map<String, Value> {
    let mut out = Map::new();
    for (key, new) in after {
        let old = before.get(key).unwrap_or(&Value::Null);
        if !py_eq(old, new) {
            let value = if long.contains(&key.as_str()) {
                Value::Null
            } else {
                Value::Array(vec![old.clone(), new.clone()])
            };
            out.insert(key.clone(), value);
        }
    }
    out
}

/// Python's `==` on JSON values: numbers by value (1 == 1.0) and booleans as
/// 0 and 1.
pub fn py_eq(a: &Value, b: &Value) -> bool {
    let number = |v: &Value| match v {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Number(n) => n.as_f64(),
        _ => None,
    };
    match (a, b) {
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(x, y)| py_eq(x, y)),
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| py_eq(v, w)))
        }
        (Value::Bool(x), Value::Bool(y)) => x == y,
        (Value::Number(x), Value::Number(y)) if x.is_i64() && y.is_i64() => x == y,
        _ => match (number(a), number(b)) {
            (Some(x), Some(y)) => x == y,
            _ => a == b,
        },
    }
}

/// A title's name for a target label, with the season when there is one.
pub fn work_label(title: Option<&str>, media_type: &str, tmdb_id: i64, season: Option<i32>) -> String {
    let name = title.map_or_else(|| format!("{media_type} {tmdb_id}"), str::to_owned);
    match season {
        None => name,
        Some(season) => format!("{name} season {season}"),
    }
}

/// A catalog title (target type = its media type), with the season in the label.
pub async fn title_target(db: &mut PgConnection, media_type: &str, tmdb_id: i64, season: Option<i32>) -> sqlx::Result<Target> {
    let name: Option<String> = sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
        .bind(media_type)
        .bind(tmdb_id)
        .fetch_optional(db)
        .await?;
    let kind = if media_type == "movie" { "movie" } else { "tv" };
    Ok(Target::new(kind, Some(tmdb_id), work_label(name.as_deref(), media_type, tmdb_id, season)))
}

/// A claim as an entry's target: its work's name.
pub fn claim_target(claim: &Claim) -> Target {
    Target::new(
        "claim",
        Some(claim.id),
        work_label(Some(&claim.title_snapshot), &claim.media_type, claim.tmdb_id, claim.season_number),
    )
}

/// Whose claim and which variant, for an activity entry's details.
pub async fn claim_details(db: &mut PgConnection, claim: &Claim) -> sqlx::Result<Map<String, Value>> {
    let owner: Option<String> = sqlx::query_scalar("SELECT username FROM app_user WHERE id = $1")
        .bind(claim.member_id)
        .fetch_optional(db)
        .await?;
    let mut details = Map::new();
    details.insert("owner".into(), json!(owner));
    details.insert("variant".into(), json!(claim.variant_key));
    Ok(details)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn every_action_has_a_known_area() {
        for (key, area, sentence) in ACTIONS {
            assert!(AREAS.iter().any(|(a, _)| a == area), "{key}");
            assert!(!sentence.is_empty());
        }
    }

    #[test]
    fn changes_lists_only_differences() {
        let before = json!({"a": 1, "b": "x", "css": "old"});
        let after = json!({"a": 1, "b": "y", "css": "new", "c": true});
        let diff = changes(before.as_object().unwrap(), after.as_object().unwrap(), &["css"]);
        assert_eq!(Value::Object(diff), json!({"b": ["x", "y"], "css": null, "c": [null, true]}));
    }

    #[test]
    fn labels() {
        assert_eq!(work_label(Some("Dune"), "movie", 1, None), "Dune");
        assert_eq!(work_label(None, "tv", 7, Some(2)), "tv 7 season 2");
    }
}
