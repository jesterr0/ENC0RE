//! Group configuration: name, claimable scopes, and the variant profile (the
//! Python core's `enc0re.web.routes.group`).

use std::collections::BTreeMap;

use axum::body::Bytes;
use axum::extract::State;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::claiming::clear_deadlines;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::matching::decide::{Projection, project_evidence, read_name};
use crate::matching::parser::Attributes;
use crate::matching::queue::{requeue, requeue_reread};
use crate::settings::{self, NAV_ITEMS, SCOPES};
use crate::variants::{
    AttributeDef, Profile, ProfileChange, ProfileDef, QualifierDef, ReviewItem, ValueDef, apply_profile,
    attribute_presets, current_profile, parse_key, qualifier_presets, review_items,
};
use crate::web::AppState;
use crate::web::pyval::{self, Loc, at, json_body, list, literal, loc, model};
use crate::web::routes::profile_body::profile_def;
use crate::web::session::{Admin, CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/group", get(get_group).patch(update_group))
        .route("/variant-profile", axum::routing::put(replace_profile))
        .route("/variant-profile/preview", post(preview_profile))
        .route("/variant-profile/try", post(try_name))
        .route("/variant-profile/review", get(profile_review))
}

#[derive(Serialize)]
struct VariantOut {
    key: String,
    label: String,
    assignment: BTreeMap<String, String>,
}

#[derive(Serialize)]
struct ProfileOut {
    version: i32,
    /// What a manager edits and saves: without the custom values.
    definition: ProfileDef,
    /// Values members typed in when claiming, by qualifier key.
    custom_values: Map<String, Value>,
    variants: Vec<VariantOut>,
    attribute_presets: Vec<AttributeDef>,
    qualifier_presets: Vec<QualifierDef>,
}

#[derive(Serialize)]
struct GroupOut {
    name: String,
    scopes: Vec<String>,
    active_limit: Option<i64>,
    existing_release_rule: String,
    lifetime_days: Option<i64>,
    reminder_days: i64,
    group_tags: Vec<String>,
    untagged: String,
    tolerance_hours: f64,
    manual_completion_role: String,
    catalog_refresh_hours: i64,
    /// Who must use two-factor login (docs/scope/two-factor.md).
    require_two_factor: String,
    /// Header links members don't see.
    nav_hidden: Vec<String>,
    profile: ProfileOut,
}

async fn profile_out(db: &mut PgConnection) -> sqlx::Result<ProfileOut> {
    let p = current_profile(db).await?;
    let mut custom_values = Map::new();
    for q in &p.definition.qualifiers {
        let custom: Vec<&ValueDef> = q.values.iter().filter(|v| p.custom.contains(&(q.key.clone(), v.key.clone()))).collect();
        if !custom.is_empty() {
            custom_values.insert(q.key.clone(), json!(custom));
        }
    }
    Ok(ProfileOut {
        version: p.version,
        definition: p.base_definition(),
        custom_values,
        variants: p
            .variants
            .iter()
            .map(|v| VariantOut { key: v.key.clone(), label: v.label.clone(), assignment: v.assignment.clone() })
            .collect(),
        attribute_presets: attribute_presets(),
        qualifier_presets: qualifier_presets(),
    })
}

async fn setting(db: &mut PgConnection, key: &str) -> sqlx::Result<Value> {
    settings::get(&mut *db, key).await
}

async fn group_out(db: &mut PgConnection) -> sqlx::Result<GroupOut> {
    let text = |v: Value| v.as_str().unwrap_or_default().to_owned();
    Ok(GroupOut {
        name: text(setting(db, "group.name").await?),
        scopes: settings::enabled_scopes(&mut *db).await?,
        active_limit: setting(db, "claims.active_limit").await?.as_i64(),
        existing_release_rule: text(setting(db, "claims.existing_release_rule").await?),
        lifetime_days: setting(db, "claims.lifetime_days").await?.as_i64(),
        reminder_days: setting(db, "claims.reminder_days").await?.as_i64().unwrap_or(0),
        group_tags: serde_json::from_value(setting(db, "matching.group_tags").await?).unwrap_or_default(),
        untagged: text(setting(db, "matching.untagged").await?),
        tolerance_hours: setting(db, "matching.tolerance_hours").await?.as_f64().unwrap_or(0.0),
        manual_completion_role: text(setting(db, "claims.manual_completion_role").await?),
        catalog_refresh_hours: setting(db, "catalog.refresh_interval_hours").await?.as_i64().unwrap_or(0),
        require_two_factor: text(setting(db, "auth.require_two_factor").await?),
        nav_hidden: settings::nav_hidden(&mut *db).await?,
        profile: profile_out(db).await?,
    })
}

async fn get_group(State(state): State<AppState>, CurrentUser(_): CurrentUser) -> ApiResult<Json<GroupOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(group_out(&mut db).await?))
}

const GROUP_SETTING_KEYS: &[&str] = &[
    "group.name",
    "claims.scopes",
    "claims.active_limit",
    "claims.existing_release_rule",
    "claims.lifetime_days",
    "claims.reminder_days",
    "claims.manual_completion_role",
    "matching.group_tags",
    "matching.untagged",
    "matching.tolerance_hours",
    "catalog.refresh_interval_hours",
    "auth.require_two_factor",
    "nav.hidden",
];

/// A checked `GroupPatch`. `Some(None)` sends null ("no limit").
#[derive(Default)]
struct GroupPatch {
    name: Option<String>,
    scopes: Option<Vec<String>>,
    active_limit: Option<Option<i64>>,
    existing_release_rule: Option<String>,
    lifetime_days: Option<Option<i64>>,
    reminder_days: Option<i64>,
    group_tags: Option<Vec<String>>,
    untagged: Option<String>,
    tolerance_hours: Option<f64>,
    manual_completion_role: Option<String>,
    catalog_refresh_hours: Option<i64>,
    require_two_factor: Option<String>,
    nav_hidden: Option<Vec<String>>,
}

fn parse_group_patch(body: &Bytes) -> ApiResult<GroupPatch> {
    let value = json_body(body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = model(&mut errors, &base, &value) else {
        return Err(errors.into_error());
    };
    let e = &mut errors;
    // Left out or null keeps a field's value, except where null means "none".
    let given = |name: &str| obj.get(name).filter(|v| !v.is_null());
    let field = |name: &str| -> Loc { at(&base, name) };
    let nullable_int = |e: &mut ValidationErrors, name: &str, min: i64, max: i64| match obj.get(name)? {
        Value::Null => Some(None),
        v => pyval::int(e, &field(name), v, Some(min), Some(max)).map(Some),
    };
    let p = GroupPatch {
        name: given("name").and_then(|v| pyval::string(e, &field("name"), v, 1, Some(100))),
        scopes: given("scopes").and_then(|v| list(e, &field("scopes"), v, 1, None, |e, l, i| literal(e, l, i, SCOPES))),
        active_limit: nullable_int(e, "active_limit", 1, 1000),
        existing_release_rule:
            given("existing_release_rule").and_then(|v| literal(e, &field("existing_release_rule"), v, &["warn", "block"])),
        lifetime_days: nullable_int(e, "lifetime_days", 1, 3650),
        reminder_days: given("reminder_days").and_then(|v| pyval::int(e, &field("reminder_days"), v, Some(0), Some(365))),
        group_tags: given("group_tags")
            .and_then(|v| list(e, &field("group_tags"), v, 0, Some(32), |e, l, i| pyval::string(e, l, i, 1, Some(64)))),
        untagged: given("untagged").and_then(|v| literal(e, &field("untagged"), v, &["review", "ignore"])),
        tolerance_hours:
            given("tolerance_hours").and_then(|v| pyval::float(e, &field("tolerance_hours"), v, Some(0), Some(168))),
        manual_completion_role:
            given("manual_completion_role").and_then(|v| literal(e, &field("manual_completion_role"), v, &["manager", "admin"])),
        catalog_refresh_hours:
            given("catalog_refresh_hours").and_then(|v| pyval::int(e, &field("catalog_refresh_hours"), v, Some(1), Some(168))),
        require_two_factor: given("require_two_factor")
            .and_then(|v| literal(e, &field("require_two_factor"), v, &["off", "managers", "everyone"])),
        nav_hidden:
            given("nav_hidden").and_then(|v| list(e, &field("nav_hidden"), v, 0, None, |e, l, i| literal(e, l, i, NAV_ITEMS))),
    };
    errors.finish()?;
    Ok(p)
}

async fn update_group(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<GroupOut>> {
    let body = parse_group_patch(&body)?;
    let mut tx = state.pool.begin().await?;
    let mut before = Map::new();
    for key in GROUP_SETTING_KEYS {
        before.insert((*key).to_owned(), setting(&mut tx, key).await?);
    }
    apply_group(&mut tx, &body, &authed.user).await?;
    let mut after = Map::new();
    for key in GROUP_SETTING_KEYS {
        after.insert((*key).to_owned(), setting(&mut tx, key).await?);
    }
    let diff = activity::changes(&before, &after, &[]);
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "settings.group", Target::site(), details).await?;
    }
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(group_out(&mut db).await?))
}

async fn apply_group(db: &mut PgConnection, body: &GroupPatch, actor: &crate::models::User) -> ApiResult<()> {
    let by = Some(actor.id);
    if let Some(name) = &body.name {
        settings::set(&mut *db, "group.name", &json!(name.trim()), by).await?;
    }
    if let Some(scopes) = &body.scopes {
        let mut scopes = scopes.clone();
        scopes.sort();
        scopes.dedup();
        settings::set(&mut *db, "claims.scopes", &json!(scopes), by).await?;
    }
    if let Some(limit) = body.active_limit {
        settings::set(&mut *db, "claims.active_limit", &json!(limit), by).await?;
    }
    if let Some(rule) = &body.existing_release_rule {
        settings::set(&mut *db, "claims.existing_release_rule", &json!(rule), by).await?;
    }
    if let Some(days) = body.lifetime_days {
        if days.is_none() && !setting(db, "claims.lifetime_days").await?.is_null() {
            // Claims no longer expire, so the ones that would have don't either.
            clear_deadlines(db).await?;
        }
        settings::set(&mut *db, "claims.lifetime_days", &json!(days), by).await?;
    }
    if let Some(days) = body.reminder_days {
        settings::set(&mut *db, "claims.reminder_days", &json!(days), by).await?;
    }
    if let Some(role) = &body.manual_completion_role {
        settings::set(&mut *db, "claims.manual_completion_role", &json!(role), by).await?;
    }
    if let Some(tags) = &body.group_tags {
        let mut tags: Vec<String> = tags.iter().map(|t| t.trim().to_owned()).filter(|t| !t.is_empty()).collect();
        tags.sort();
        tags.dedup();
        tags.sort_by_key(|t| t.to_lowercase());
        if json!(tags) != setting(db, "matching.group_tags").await? {
            settings::set(&mut *db, "matching.group_tags", &json!(tags), by).await?;
            requeue(db, &["unresolved", "ignored"]).await?;
        }
    }
    if let Some(untagged) = &body.untagged
        && json!(untagged) != setting(db, "matching.untagged").await?
    {
        settings::set(&mut *db, "matching.untagged", &json!(untagged), by).await?;
        requeue(db, &["unresolved", "ignored"]).await?;
    }
    if let Some(hours) = body.tolerance_hours
        && Some(hours) != setting(db, "matching.tolerance_hours").await?.as_f64()
    {
        settings::set(&mut *db, "matching.tolerance_hours", &json!(hours), by).await?;
        requeue(db, &["unresolved"]).await?;
    }
    if let Some(hours) = body.catalog_refresh_hours {
        settings::set(&mut *db, "catalog.refresh_interval_hours", &json!(hours), by).await?;
    }
    if let Some(level) = &body.require_two_factor {
        // A manager can't lock themselves out of every page but Account.
        let required = level == "everyone" || (level == "managers" && actor.is_staff());
        if required && !actor.two_factor_enabled() {
            return Err(ApiError::conflict("Turn on two-factor login for your own account first."));
        }
        settings::set(&mut *db, "auth.require_two_factor", &json!(level), by).await?;
    }
    if let Some(hidden) = &body.nav_hidden {
        let hidden: Vec<&str> = NAV_ITEMS.iter().copied().filter(|k| hidden.iter().any(|h| h == k)).collect();
        settings::set(&mut *db, "nav.hidden", &json!(hidden), by).await?;
    }
    Ok(())
}

// ---------------------------------------------------------------- variant profile

#[derive(Serialize)]
struct ReviewItemOut {
    claim_id: i64,
    variant_key: String,
    reason: &'static str,
    proposed_key: Option<String>,
    member: Option<String>,
    title: Option<String>,
    media_type: Option<String>,
    season_number: Option<i32>,
}

#[derive(Serialize)]
struct ProfileChangeOut {
    version: i32,
    rekeyed_claims: usize,
    rekeyed_releases: usize,
    review: Vec<ReviewItemOut>,
}

async fn with_claim_details(db: &mut PgConnection, items: Vec<ReviewItem>) -> sqlx::Result<Vec<ReviewItemOut>> {
    let ids: Vec<i64> = items.iter().map(|i| i.claim_id).collect();
    let rows: Vec<(i64, String, String, Option<i32>, String)> = sqlx::query_as(
        "SELECT c.id, c.title_snapshot, c.media_type, c.season_number, u.username \
         FROM claim c JOIN app_user u ON u.id = c.member_id WHERE c.id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(db)
    .await?;
    let details: std::collections::HashMap<i64, _> = rows.into_iter().map(|r| (r.0, r)).collect();
    Ok(items
        .into_iter()
        .map(|item| {
            let d = details.get(&item.claim_id);
            ReviewItemOut {
                claim_id: item.claim_id,
                variant_key: item.variant_key,
                reason: item.reason,
                proposed_key: item.proposed_key,
                member: d.map(|d| d.4.clone()),
                title: d.map(|d| d.1.clone()),
                media_type: d.map(|d| d.2.clone()),
                season_number: d.and_then(|d| d.3),
            }
        })
        .collect())
}

async fn change_out(db: &mut PgConnection, change: ProfileChange) -> sqlx::Result<ProfileChangeOut> {
    Ok(ProfileChangeOut {
        version: change.version,
        rekeyed_claims: change.rekeyed_claims,
        rekeyed_releases: change.rekeyed_releases,
        review: with_claim_details(db, change.review).await?,
    })
}

fn profile_body(body: &Bytes) -> ApiResult<ProfileDef> {
    let value = json_body(body)?;
    let mut errors = ValidationErrors::default();
    match profile_def(&mut errors, &loc(&["body"]), &value) {
        Some(def) => Ok(def),
        None => Err(errors.into_error()),
    }
}

/// What applying this profile would do. Changes nothing.
async fn preview_profile(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<ProfileChangeOut>> {
    let def = profile_body(&body)?;
    let mut tx = state.pool.begin().await?;
    let change = apply_profile(&mut tx, &def, Some(authed.user.id), true).await?;
    let out = change_out(&mut tx, change).await?;
    tx.rollback().await?;
    Ok(Json(out))
}

async fn replace_profile(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<ProfileChangeOut>> {
    let def = profile_body(&body)?;
    let mut tx = state.pool.begin().await?;
    let change = apply_profile(&mut tx, &def, Some(authed.user.id), false).await?;
    let some = |n: usize| if n == 0 { Value::Null } else { json!(n) };
    let details = Map::from_iter([
        ("rekeyed_claims".to_owned(), some(change.rekeyed_claims)),
        ("rekeyed_releases".to_owned(), some(change.rekeyed_releases)),
    ]);
    let target = Target::new("site", None, format!("version {}", change.version));
    activity::record(&mut tx, Some(&authed.user), "settings.variant_profile", target, details).await?;
    // Attributes and qualifiers decide what a release name means: match again
    // what waits for review or was ignored (completed claims never reopen).
    requeue(&mut tx, &["unresolved", "ignored"]).await?;
    requeue_reread(&mut tx).await?;
    let out = change_out(&mut tx, change).await?;
    tx.commit().await?;
    Ok(Json(out))
}

#[derive(Serialize)]
struct TryNameOut {
    /// What the parser read: attribute or qualifier key -> values found.
    attributes: Attributes,
    group: Option<String>,
    scope: Option<String>,
    season: Option<i64>,
    /// ok (one variant) | ambiguous | none (fits no variant) | missing.
    outcome: &'static str,
    variants: Vec<VariantOut>,
    missing: Option<String>,
}

/// Read a release name the way matching would, against the current profile or
/// a draft, so a manager can check labels and aliases before saving.
async fn try_name(State(state): State<AppState>, Admin(_): Admin, body: Bytes) -> ApiResult<Json<TryNameOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = model(&mut errors, &base, &value) else {
        return Err(errors.into_error());
    };
    let name = pyval::required(&mut errors, &base, obj, "name")
        .and_then(|v| pyval::string(&mut errors, &at(&base, "name"), v, 1, Some(512)));
    let definition = match obj.get("definition") {
        None | Some(Value::Null) => None,
        Some(v) => profile_def(&mut errors, &at(&base, "definition"), v),
    };
    errors.finish()?;
    let name = name.unwrap_or_default();
    let profile = match definition {
        Some(def) => Profile::build(0, def, &[]),
        None => current_profile(&mut *state.pool.acquire().await?).await?,
    };
    let evidence = read_name(&profile, &name, None, &[]);
    let (outcome, keys, missing) = match project_evidence(&profile, &evidence) {
        Projection::Ok(key) => ("ok", vec![key], None),
        Projection::Ambiguous(keys) => ("ambiguous", keys, None),
        Projection::None => ("none", Vec::new(), None),
        Projection::Missing(label) => ("missing", Vec::new(), Some(label)),
    };
    let variants = keys
        .into_iter()
        .map(|k| VariantOut { label: profile.label_or_key(&k), assignment: parse_key(&k).unwrap_or_default(), key: k })
        .collect();
    Ok(Json(TryNameOut {
        attributes: evidence.attributes,
        group: evidence.group,
        scope: evidence.scope,
        season: evidence.season,
        outcome,
        variants,
        missing,
    }))
}

/// Active claims whose variant is not part of the current profile.
async fn profile_review(State(state): State<AppState>, Manager(_): Manager) -> ApiResult<Json<Vec<ReviewItemOut>>> {
    let mut db = state.pool.acquire().await?;
    let items = review_items(&mut db).await?;
    Ok(Json(with_claim_details(&mut db, items).await?))
}
