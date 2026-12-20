//! Member labels: definitions and assignment (managers), and the username map
//! every member's browser loads once (the Python core's
//! `enc0re.web.routes.labels`, docs/scope/member-labels.md).

use std::collections::BTreeMap;

use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, put};
use axum::{Json, Router};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::labels::{
    self, Assignment, ICONS, Label, LabelError, LabelFields, MAX_LABELS, MAX_PER_MEMBER, assignments, lock_labels,
    member_counts, member_labels,
};
use crate::models::User;
use crate::web::AppState;
use crate::web::extract::{Body, PathParams};
use crate::web::session::{Authed, CurrentUser, Manager, lock_staff_access};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/labels", get(get_labels).post(add_label))
        .route("/labels/order", put(order_labels))
        .route("/labels/{label_id}", patch(edit_label).delete(delete_label))
        .route("/members/{user_id}/labels", put(put_member_labels))
}

impl From<LabelError> for ApiError {
    fn from(e: LabelError) -> Self {
        ApiError::new(StatusCode::from_u16(e.0).unwrap_or(StatusCode::UNPROCESSABLE_ENTITY), e.1)
    }
}

#[derive(Serialize)]
struct LabelOut {
    id: i64,
    slug: String,
    name: String,
    color: String,
    icon: Option<String>,
    colors_name: bool,
    visible: bool,
    position: i32,
    /// Contribution: a minimum override, or exempt.
    min_points: Option<f64>,
    exempt: bool,
    /// Forum: members with this label moderate it.
    forum_moderator: bool,
    /// Managers only; 0 for members.
    member_count: i64,
}

fn label_out(l: Label, member_count: i64) -> LabelOut {
    LabelOut {
        id: l.id,
        slug: l.slug,
        name: l.name,
        color: l.color,
        icon: l.icon,
        colors_name: l.colors_name,
        visible: l.visible,
        position: l.position,
        min_points: l.min_points,
        exempt: l.exempt,
        forum_moderator: l.forum_moderator,
        member_count,
    }
}

#[derive(Serialize)]
struct LabelsOut {
    labels: Vec<LabelOut>,
    /// Username → label IDs in display order.
    members: BTreeMap<String, Vec<i64>>,
    icons: Vec<&'static str>,
    max_labels: i64,
    max_per_member: usize,
}

/// Definitions plus username → label IDs, filtered to what the caller may see.
async fn get_labels(State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<Json<LabelsOut>> {
    let mut db = state.pool.acquire().await?;
    let manager = authed.user.is_staff();
    let counts = if manager { member_counts(&mut db).await? } else { Default::default() };
    let labels = labels::labels(&mut db, manager)
        .await?
        .into_iter()
        .map(|l| {
            let n = counts.get(&l.id).copied().unwrap_or(0);
            label_out(l, n)
        })
        .collect();
    Ok(Json(LabelsOut {
        labels,
        members: labels::username_map(&mut db, manager).await?,
        icons: ICONS.to_vec(),
        max_labels: MAX_LABELS,
        max_per_member: MAX_PER_MEMBER,
    }))
}

/// Tells a field sent as null (`Some(None)`) from one left out (`None`).
fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(d: D) -> Result<Option<Option<T>>, D::Error> {
    Option::<T>::deserialize(d).map(Some)
}

#[derive(Deserialize)]
struct LabelIn {
    name: String,
    color: String,
    #[serde(default)]
    icon: Option<String>,
    #[serde(default)]
    colors_name: bool,
    #[serde(default = "yes")]
    visible: bool,
    #[serde(default)]
    min_points: Option<f64>,
    #[serde(default)]
    exempt: bool,
    #[serde(default)]
    forum_moderator: bool,
}

fn yes() -> bool {
    true
}

#[derive(Deserialize)]
struct LabelPatch {
    #[serde(default)]
    name: Option<String>,
    #[serde(default)]
    color: Option<String>,
    #[serde(default, deserialize_with = "present")]
    icon: Option<Option<String>>,
    #[serde(default)]
    colors_name: Option<bool>,
    #[serde(default)]
    visible: Option<bool>,
    #[serde(default, deserialize_with = "present")]
    min_points: Option<Option<f64>>,
    #[serde(default)]
    exempt: Option<bool>,
    #[serde(default)]
    forum_moderator: Option<bool>,
}

fn max_len(errors: &mut ValidationErrors, field: &str, value: Option<&str>, max: usize) {
    if value.is_some_and(|v| v.chars().count() > max) {
        errors.push(&["body", field], "string_too_long", format!("String should have at most {max} characters"));
    }
}

fn require_admin(user: &User) -> ApiResult<()> {
    if user.is_admin() { Ok(()) } else { Err(ApiError::forbidden("Admin permission required.")) }
}

fn label_target(l: &Label) -> Target {
    Target::new("label", Some(l.id), &l.name)
}

async fn add_label(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    Body(body): Body<LabelIn>,
) -> ApiResult<Response> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "name", Some(&body.name), 200);
    max_len(&mut errors, "color", Some(&body.color), 20);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    if body.forum_moderator || body.exempt || body.min_points.is_some() {
        lock_staff_access(&mut tx, &mut authed).await?;
        require_admin(&authed.user)?;
    }
    let fields = LabelFields {
        name: Some(body.name),
        color: Some(body.color),
        icon: Some(body.icon),
        colors_name: Some(body.colors_name),
        visible: Some(body.visible),
        min_points: Some(body.min_points),
        exempt: Some(body.exempt),
        forum_moderator: Some(body.forum_moderator),
    };
    let label = labels::create_label(&mut tx, &fields).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "label.created", label_target(&label)).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(label_out(label, 0))).into_response())
}

async fn get_label(db: &mut PgConnection, label_id: i64) -> ApiResult<Label> {
    Label::by_id(db, label_id).await?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, "No such label."))
}

fn fields_of(l: &Label) -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("name".into(), json!(l.name));
    m.insert("color".into(), json!(l.color));
    m.insert("icon".into(), json!(l.icon));
    m.insert("colors_name".into(), json!(l.colors_name));
    m.insert("visible".into(), json!(l.visible));
    m.insert("min_points".into(), json!(l.min_points));
    m.insert("exempt".into(), json!(l.exempt));
    m.insert("forum_moderator".into(), json!(l.forum_moderator));
    m
}

async fn edit_label(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(label_id): PathParams<i64>,
    Body(body): Body<LabelPatch>,
) -> ApiResult<Json<LabelOut>> {
    let mut errors = ValidationErrors::default();
    max_len(&mut errors, "name", body.name.as_deref(), 200);
    max_len(&mut errors, "color", body.color.as_deref(), 20);
    errors.finish()?;
    let mut tx = state.pool.begin().await?;
    lock_staff_access(&mut tx, &mut authed).await?;
    lock_labels(&mut tx).await?;
    let label = get_label(&mut tx, label_id).await?;
    // null clears only the nullable fields (icon, min_points).
    let fields = LabelFields {
        name: body.name,
        color: body.color,
        icon: body.icon,
        colors_name: body.colors_name,
        visible: body.visible,
        min_points: body.min_points,
        exempt: body.exempt,
        forum_moderator: body.forum_moderator,
    };
    let policy_change = fields.forum_moderator.is_some_and(|v| v != label.forum_moderator)
        || fields.exempt.is_some_and(|v| v != label.exempt)
        || fields.min_points.is_some_and(|v| v != label.min_points);
    if label.is_policy() || policy_change {
        require_admin(&authed.user)?;
    }
    let before = fields_of(&label);
    let edited = labels::update_label(&mut tx, &label, &fields).await?;
    let diff = activity::changes(&before, &fields_of(&edited), &[]);
    if !diff.is_empty() {
        let details = Map::from_iter([("changes".to_owned(), Value::Object(diff))]);
        activity::record(&mut tx, Some(&authed.user), "label.edited", label_target(&edited), details).await?;
    }
    let count = member_counts(&mut tx).await?.get(&edited.id).copied().unwrap_or(0);
    tx.commit().await?;
    Ok(Json(label_out(edited, count)))
}

/// Removes the label from every member who has it.
async fn delete_label(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(label_id): PathParams<i64>,
) -> ApiResult<StatusCode> {
    let mut tx = state.pool.begin().await?;
    lock_staff_access(&mut tx, &mut authed).await?;
    lock_labels(&mut tx).await?;
    let label = get_label(&mut tx, label_id).await?;
    if label.is_policy() {
        require_admin(&authed.user)?;
    }
    activity::record_plain(&mut tx, Some(&authed.user), "label.deleted", label_target(&label)).await?;
    sqlx::query("DELETE FROM member_label WHERE id = $1").bind(label.id).execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
struct OrderIn {
    ids: Vec<i64>,
}

async fn order_labels(
    State(state): State<AppState>,
    Manager(authed): Manager,
    Body(body): Body<OrderIn>,
) -> ApiResult<StatusCode> {
    too_long(&body.ids, MAX_LABELS as usize, "ids")?;
    let mut tx = state.pool.begin().await?;
    labels::reorder(&mut tx, &body.ids).await?;
    activity::record_plain(&mut tx, Some(&authed.user), "label.reordered", Target::site()).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

fn too_long<T>(items: &[T], max: usize, field: &str) -> ApiResult<()> {
    if items.len() > max {
        return Err(ValidationErrors::default()
            .field(
                &["body", field],
                "too_long",
                format!("List should have at most {max} items after validation, not {}", items.len()),
            )
            .into_error());
    }
    Ok(())
}

#[derive(Deserialize)]
struct MemberLabelsIn {
    label_ids: Vec<i64>,
}

async fn put_member_labels(
    State(state): State<AppState>,
    Manager(mut authed): Manager,
    PathParams(user_id): PathParams<i64>,
    Body(body): Body<MemberLabelsIn>,
) -> ApiResult<Json<Vec<Assignment>>> {
    too_long(&body.label_ids, 64, "label_ids")?;
    let mut tx = state.pool.begin().await?;
    lock_staff_access(&mut tx, &mut authed).await?;
    lock_labels(&mut tx).await?;
    let Some(user) = User::by_id(&mut *tx, user_id).await? else {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Member not found."));
    };
    let current = member_labels(&mut tx, user.id, true).await?;
    check_assignment_rights(&mut tx, &authed, &user, &current, &body.label_ids).await?;
    let before: Vec<String> = current.iter().map(|l| l.name.clone()).collect();
    labels::set_member_labels(&mut tx, user.id, &body.label_ids, authed.user.id).await?;
    let after: Vec<String> = member_labels(&mut tx, user.id, true).await?.into_iter().map(|l| l.name).collect();
    if before != after {
        let details = Map::from_iter([("changes".to_owned(), json!({"labels": [before, after]}))]);
        activity::record(&mut tx, Some(&authed.user), "member.labels_set", Target::member(&user), details).await?;
    }
    let out = assignments(&mut tx, Some(user.id)).await?.remove(&user.id).unwrap_or_default();
    tx.commit().await?;
    Ok(Json(out))
}

/// Managers may label members, but staff and policy labels need an admin.
async fn check_assignment_rights(
    db: &mut PgConnection,
    authed: &Authed,
    user: &User,
    current: &[Label],
    wanted: &[i64],
) -> ApiResult<()> {
    if authed.user.is_admin() {
        return Ok(());
    }
    if user.is_staff() {
        require_admin(&authed.user)?;
    }
    let have: Vec<i64> = current.iter().map(|l| l.id).collect();
    let changed: Vec<i64> = have
        .iter()
        .filter(|id| !wanted.contains(id))
        .chain(wanted.iter().filter(|id| !have.contains(id)))
        .copied()
        .collect();
    let all = labels::labels(db, true).await?;
    if all.iter().any(|l| changed.contains(&l.id) && l.is_policy()) {
        require_admin(&authed.user)?;
    }
    Ok(())
}
