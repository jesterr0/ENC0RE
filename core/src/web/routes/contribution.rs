//! Contribution module routes (the Python core's
//! `enc0re.web.routes.contribution`). Every route but the settings answers
//! 404 `module_disabled` while the module is off, for every role, before any
//! sign-in check. The settings stay reachable so an admin can switch it on.

use std::collections::HashMap;

use axum::body::Bytes;
use axum::extract::{FromRequestParts, RawPathParams, RawQuery, State};
use axum::http::StatusCode;
use axum::http::request::Parts;
use axum::routing::{get, post, put};
use axum::{Json, Router};
use chrono::{NaiveTime, Utc};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::activity::{self, Target};
use crate::claiming::Claim;
use crate::contribution::{self, MemberView, Rule, STATUS_ORDER, Summary};
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::ingest::timestamp::parse_date;
use crate::models::User;
use crate::settings;
use crate::time::Ts;
use crate::variants;
use crate::web::pyval::py_repr;
use crate::web::AppState;
use crate::web::pyval::{self, Loc, at, json_body, loc, py_int, py_strip};
use crate::web::routes::branding::{record_settings, settings_before};
use crate::web::session::{Admin, CurrentUser, Manager};

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/contribution/settings", get(get_settings).patch(update_settings))
        .route("/contribution/me", get(my_contribution))
        .route("/contribution/notice/dismiss", post(dismiss))
        .route("/contribution/members", get(members))
        .route("/contribution/members/{member_id}", get(member))
        .route("/contribution/members/{member_id}/adjustments", post(add_adjustment))
        .route("/contribution/entries/{entry_id}/points", put(set_points))
        .route("/contribution/members/{member_id}/recompute", post(recompute))
}

const STATUSES: [&str; 4] = ["on_track", "at_risk", "below", "new"];
const CATEGORIES: [&str; 4] = ["bonus", "correction", "carry_over", "other"];
const SETTING_NAMES: [&str; 7] =
    ["enabled", "rules", "window_days", "round_up_seasons", "grace_days", "warning_days", "minimum"];

fn error(status: StatusCode, code: &str, message: &str) -> ApiError {
    ApiError::coded(status, code, message)
}

/// The module is on: checked before the sign-in, as FastAPI runs the route's
/// own dependencies first.
struct Enabled;

impl FromRequestParts<AppState> for Enabled {
    type Rejection = ApiError;

    async fn from_request_parts(_parts: &mut Parts, state: &AppState) -> Result<Self, ApiError> {
        let mut db = state.pool.acquire().await?;
        if contribution::enabled(&mut db).await? {
            Ok(Enabled)
        } else {
            Err(error(StatusCode::NOT_FOUND, "module_disabled", "Contribution tracking is off."))
        }
    }
}

/// An int path parameter with its error kept, so FastAPI's single 422 for
/// path, query and body can be built.
pub(super) struct PathId(pub(super) Option<i64>, pub(super) ValidationErrors);

impl<S: Send + Sync> FromRequestParts<S> for PathId {
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, ApiError> {
        let raw = RawPathParams::from_request_parts(parts, state).await.map_err(|_| ApiError::not_found())?;
        let mut errors = ValidationErrors::default();
        let (name, value) = raw.iter().next().ok_or_else(ApiError::not_found)?;
        let id = py_int(value);
        if id.is_none() {
            errors.push(&["path", name], "int_parsing", "Input should be a valid integer, unable to parse string as an integer");
        }
        Ok(PathId(id, errors))
    }
}

/// The last value of each query parameter, as Starlette reads them.
fn query(raw: Option<String>) -> HashMap<String, String> {
    url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect()
}

fn all_param(errors: &mut ValidationErrors, q: &HashMap<String, String>) -> bool {
    q.get("all").and_then(|v| pyval::boolean(errors, &loc(&["query", "all"]), &Value::String(v.clone()))).unwrap_or(false)
}

// ---------------------------------------------------------------- rules

fn slug(s: &str) -> bool {
    // Python's `re.match` with `$`, which also matches before a final newline.
    let s = s.strip_suffix('\n').unwrap_or(s);
    let mut chars = s.chars();
    let first = chars.next().is_some_and(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
    first && s.len() <= 32 && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

fn rule(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<Rule> {
    let Value::Object(obj) = value else {
        errors.push_at(loc.clone(), "model_attributes_type", "Input should be a valid dictionary or object to extract fields from");
        return None;
    };
    let mut own = ValidationErrors::default();
    let label = pyval::required(&mut own, loc, obj, "label").and_then(|v| pyval::string(&mut own, &at(loc, "label"), v, 1, Some(60)));
    let matches = match obj.get("match") {
        None => Some(Default::default()),
        Some(Value::Object(m)) if m.len() > 8 => {
            // Read from JSON, pydantic-core stops counting at the limit.
            own.push_at(at(loc, "match"), "too_long", "Dictionary should have at most 8 items after validation, not more");
            None
        }
        Some(Value::Object(m)) => {
            let mut out = std::collections::BTreeMap::new();
            let mut ok = true;
            for (k, v) in m {
                match v {
                    Value::String(s) => {
                        out.insert(k.clone(), s.clone());
                    }
                    _ => {
                        own.push_at(at(&at(loc, "match"), k.as_str()), "string_type", "Input should be a valid string");
                        ok = false;
                    }
                }
            }
            ok.then_some(out)
        }
        Some(_) => {
            own.push_at(at(loc, "match"), "dict_type", "Input should be a valid dictionary");
            None
        }
    };
    let points = |own: &mut ValidationErrors, name: &str| match obj.get(name) {
        None | Some(Value::Null) => Some(None),
        Some(v) => pyval::float(own, &at(loc, name), v, Some(0), Some(1000)).map(Some),
    };
    let movie = points(&mut own, "movie");
    let episode = points(&mut own, "episode");
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let (label, matches, movie, episode) = (label?, matches?, movie?, episode?);
    if !matches.iter().all(|(k, v)| slug(k) && slug(v)) {
        pyval::value_error(errors, loc, "rule matches use variant keys and values (lowercase slugs)");
        return None;
    }
    if movie.is_none() && episode.is_none() {
        pyval::value_error(errors, loc, format!("rule {} values nothing", py_repr(&label)));
        return None;
    }
    Some(Rule { label, matches, movie, episode })
}

// ---------------------------------------------------------------- settings

#[derive(Serialize)]
struct SettingsOut {
    enabled: bool,
    window_days: i64,
    rules: Vec<Rule>,
    round_up_seasons: bool,
    minimum: Option<f64>,
    grace_days: i64,
    warning_days: i64,
    /// Completed claims without an entry: what a backfill would add.
    unbackfilled: i64,
    backfilled: Option<i64>,
}

async fn settings_out(db: &mut sqlx::PgConnection, backfilled: Option<i64>) -> ApiResult<SettingsOut> {
    let unbackfilled: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM claim c LEFT JOIN contribution_entry e ON e.claim_id = c.id \
         WHERE c.state = 'completed' AND e.id IS NULL",
    )
    .fetch_one(&mut *db)
    .await?;
    let int = |v: Value| v.as_i64().unwrap_or_default();
    Ok(SettingsOut {
        enabled: settings::get_bool(&mut *db, "contribution.enabled").await?,
        window_days: int(settings::get(&mut *db, "contribution.window_days").await?),
        rules: contribution::current_rules(db).await?,
        round_up_seasons: settings::get_bool(&mut *db, "contribution.round_up_seasons").await?,
        minimum: settings::get(&mut *db, "contribution.minimum").await?.as_f64(),
        grace_days: int(settings::get(&mut *db, "contribution.grace_days").await?),
        warning_days: int(settings::get(&mut *db, "contribution.warning_days").await?),
        unbackfilled,
        backfilled,
    })
}

async fn get_settings(State(state): State<AppState>, Admin(_): Admin) -> ApiResult<Json<SettingsOut>> {
    let mut db = state.pool.acquire().await?;
    Ok(Json(settings_out(&mut db, None).await?))
}

async fn update_settings(State(state): State<AppState>, Admin(authed): Admin, body: Bytes) -> ApiResult<Json<SettingsOut>> {
    let value = json_body(&body)?;
    let mut errors = ValidationErrors::default();
    let base = loc(&["body"]);
    let Some(obj) = pyval::model(&mut errors, &base, &value) else { return Err(errors.into_error()) };
    let present = |name: &str| obj.get(name).filter(|v| !v.is_null());
    let enabled = present("enabled").map(|v| pyval::boolean(&mut errors, &at(&base, "enabled"), v));
    let window = present("window_days").map(|v| pyval::int(&mut errors, &at(&base, "window_days"), v, Some(1), Some(3650)));
    let rules = present("rules").map(|v| pyval::list(&mut errors, &at(&base, "rules"), v, 1, Some(32), rule));
    let round_up = present("round_up_seasons").map(|v| pyval::boolean(&mut errors, &at(&base, "round_up_seasons"), v));
    // null clears the minimum; leaving the field out keeps it.
    let minimum = obj.get("minimum").map(|v| match v {
        Value::Null => Some(None),
        v => pyval::float(&mut errors, &at(&base, "minimum"), v, Some(0), Some(100_000)).map(Some),
    });
    let grace = present("grace_days").map(|v| pyval::int(&mut errors, &at(&base, "grace_days"), v, Some(0), Some(3650)));
    let warning = present("warning_days").map(|v| pyval::int(&mut errors, &at(&base, "warning_days"), v, Some(0), Some(3650)));
    let backfill = match obj.get("backfill") {
        None => Some(false),
        Some(v) => pyval::boolean(&mut errors, &at(&base, "backfill"), v),
    };
    errors.finish()?;
    // Every check passed, so each present field holds a value.
    let backfill = backfill.unwrap_or_default();

    if let Some(Some(rules)) = &rules {
        let last = rules.last().expect("at least one rule");
        if !last.matches.is_empty() || last.movie.is_none() || last.episode.is_none() {
            return Err(error(
                StatusCode::UNPROCESSABLE_ENTITY,
                "bad_rules",
                "Value error, the last rule is the default: it matches everything and values movies and episodes",
            ));
        }
    }
    let keys: Vec<String> = SETTING_NAMES.iter().map(|n| format!("contribution.{n}")).collect();
    let keys: Vec<&str> = keys.iter().map(String::as_str).collect();
    let by = Some(authed.user.id);
    let mut tx = state.pool.begin().await?;
    let before = settings_before(&mut tx, &keys).await?;
    if let Some(Some(rules)) = rules {
        settings::set(&mut *tx, "contribution.rules", &json!(rules), by).await?;
    }
    for (name, value) in [
        ("enabled", enabled.flatten().map(Value::from)),
        ("window_days", window.flatten().map(Value::from)),
        ("round_up_seasons", round_up.flatten().map(Value::from)),
        ("grace_days", grace.flatten().map(Value::from)),
        ("warning_days", warning.flatten().map(Value::from)),
    ] {
        if let Some(value) = value {
            settings::set(&mut *tx, &format!("contribution.{name}"), &value, by).await?;
        }
    }
    if let Some(Some(minimum)) = minimum {
        settings::set(&mut *tx, "contribution.minimum", &json!(minimum), by).await?;
    }
    record_settings(&mut tx, &authed.user, "settings.contribution", &keys, &before, &["contribution.rules"]).await?;
    let backfilled = if backfill { Some(contribution::backfill(&mut tx).await?) } else { None };
    contribution::refresh_standings(&mut tx, Ts(Utc::now())).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    Ok(Json(settings_out(&mut db, backfilled).await?))
}

// ---------------------------------------------------------------- views

#[derive(Serialize)]
struct SummaryOut {
    member_id: i64,
    username: String,
    joined_at: Ts,
    active_points: f64,
    all_time_points: f64,
    falling_points: f64,
    last_completion: Option<Ts>,
    needs_value: i64,
    status: &'static str,
    minimum: Option<f64>,
    exempt: bool,
}

#[derive(Serialize)]
struct EntryClaimOut {
    id: i64,
    title: String,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_label: String,
}

#[derive(Serialize)]
struct EntryOut {
    id: i64,
    kind: String,
    points: Option<f64>,
    episodes: Option<i32>,
    rule: Option<String>,
    earned_at: Ts,
    falls_off_at: Ts,
    active: bool,
    reason: Option<String>,
    category: Option<String>,
    actor: Option<String>,
    claim: Option<EntryClaimOut>,
}

#[derive(Serialize)]
struct PendingOut {
    claim: EntryClaimOut,
    points: Option<f64>,
    episodes: Option<i32>,
    rule: String,
}

#[derive(Serialize)]
struct NoticeOut {
    status: String,
    since: Ts,
}

#[derive(Serialize)]
struct MemberOut {
    summary: SummaryOut,
    minimum: Option<f64>,
    window_days: i64,
    warning_days: i64,
    entries: Vec<EntryOut>,
    pending: Vec<PendingOut>,
    notice: Option<NoticeOut>,
}

fn summary_out(s: Summary) -> SummaryOut {
    SummaryOut {
        member_id: s.member_id,
        username: s.username,
        joined_at: s.joined_at,
        active_points: s.active,
        all_time_points: s.all_time,
        falling_points: s.falling,
        last_completion: s.last_completion,
        needs_value: s.needs_value,
        status: s.status,
        minimum: s.minimum,
        exempt: s.exempt,
    }
}

async fn member_out(db: &mut sqlx::PgConnection, view: MemberView, with_notice: bool) -> ApiResult<MemberOut> {
    let profile = variants::current_profile(db).await?;
    let notice = if with_notice { contribution::notice(db, view.summary.member_id).await? } else { None };
    let int = |v: Value| v.as_i64().unwrap_or_default();
    let window_days = int(settings::get(&mut *db, "contribution.window_days").await?);
    let warning_days = int(settings::get(&mut *db, "contribution.warning_days").await?);
    let claim_out = |c: &Claim| EntryClaimOut {
        id: c.id,
        title: c.title_snapshot.clone(),
        media_type: c.media_type.clone(),
        tmdb_id: c.tmdb_id,
        season_number: c.season_number,
        variant_label: profile.label_or_key(&c.variant_key),
    };
    let entries = view
        .entries
        .into_iter()
        .map(|e| {
            let x = e.entry;
            let claim = x.claim_id.map(|id| EntryClaimOut {
                id,
                title: x.title_snapshot.unwrap_or_default(),
                media_type: x.media_type.unwrap_or_default(),
                tmdb_id: x.tmdb_id.unwrap_or_default(),
                season_number: x.season_number,
                variant_label: profile.label_or_key(x.variant_key.as_deref().unwrap_or_default()),
            });
            EntryOut {
                id: x.id,
                kind: x.kind,
                points: x.points,
                episodes: x.episodes,
                rule: x.rule,
                earned_at: x.earned_at,
                falls_off_at: e.falls_off_at,
                active: e.active,
                reason: x.reason,
                category: x.category,
                actor: x.actor,
                claim,
            }
        })
        .collect();
    let pending = view
        .pending
        .iter()
        .map(|(claim, v)| PendingOut {
            claim: claim_out(claim),
            points: v.points.as_deref().and_then(|p| p.parse().ok()),
            episodes: v.episodes,
            rule: v.rule.clone(),
        })
        .collect();
    Ok(MemberOut {
        minimum: view.summary.minimum,
        summary: summary_out(view.summary),
        window_days,
        warning_days,
        entries,
        pending,
        notice: notice.map(|(status, since)| NoticeOut { status, since }),
    })
}

async fn view(db: &mut sqlx::PgConnection, member_id: i64, include_old: bool) -> ApiResult<MemberView> {
    contribution::member_view(db, member_id, include_old)
        .await?
        .ok_or_else(|| error(StatusCode::NOT_FOUND, "not_found", "No such active member."))
}

async fn my_contribution(
    _: Enabled,
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<MemberOut>> {
    let mut errors = ValidationErrors::default();
    let all = all_param(&mut errors, &query(raw));
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let v = view(&mut db, authed.user.id, all).await?;
    Ok(Json(member_out(&mut db, v, true).await?))
}

async fn dismiss(_: Enabled, State(state): State<AppState>, CurrentUser(authed): CurrentUser) -> ApiResult<StatusCode> {
    let mut db = state.pool.acquire().await?;
    contribution::dismiss_notice(&mut db, authed.user.id).await?;
    Ok(StatusCode::NO_CONTENT)
}

/// Every active member, below first, then at risk, new, on track.
async fn members(_: Enabled, State(state): State<AppState>, Manager(_): Manager, RawQuery(raw): RawQuery) -> ApiResult<Json<Vec<SummaryOut>>> {
    let mut errors = ValidationErrors::default();
    let status = query(raw).get("status").and_then(|v| pyval::literal(&mut errors, &loc(&["query", "status"]), &Value::String(v.clone()), &STATUSES));
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let mut rows: Vec<Summary> = contribution::summaries(&mut db, None, Ts(Utc::now()))
        .await?
        .into_iter()
        .filter(|s| status.as_deref().is_none_or(|w| s.status == w))
        .collect();
    let order = |s: &str| STATUS_ORDER.iter().position(|o| *o == s).unwrap_or(0);
    rows.sort_by(|a, b| {
        order(a.status)
            .cmp(&order(b.status))
            .then(a.active.total_cmp(&b.active))
            .then_with(|| a.username.to_lowercase().cmp(&b.username.to_lowercase()))
    });
    Ok(Json(rows.into_iter().map(summary_out).collect()))
}

async fn member(
    _: Enabled,
    State(state): State<AppState>,
    Manager(_): Manager,
    PathId(id, mut errors): PathId,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<MemberOut>> {
    let all = all_param(&mut errors, &query(raw));
    errors.finish()?;
    let mut db = state.pool.acquire().await?;
    let v = view(&mut db, id.unwrap_or_default(), all).await?;
    Ok(Json(member_out(&mut db, v, false).await?))
}

fn reason(errors: &mut ValidationErrors, base: &Loc, obj: &Map<String, Value>) -> Option<String> {
    pyval::required(errors, base, obj, "reason").and_then(|v| pyval::string(errors, &at(base, "reason"), v, 1, Some(500)))
}

async fn add_adjustment(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<Json<MemberOut>> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let points = pyval::required(&mut errors, &base, obj, "points")
            .and_then(|v| pyval::float(&mut errors, &at(&base, "points"), v, Some(-100_000), Some(100_000)));
        let reason = reason(&mut errors, &base, obj);
        let category = match obj.get("category") {
            None | Some(Value::Null) => Some(None),
            Some(v) => pyval::literal(&mut errors, &at(&base, "category"), v, &CATEGORIES).map(Some),
        };
        let earned_on = match obj.get("earned_on") {
            None | Some(Value::Null) => Some(None),
            Some(Value::String(s)) => match parse_date(s) {
                Ok(d) => Some(Some(d)),
                Err((kind, msg)) => {
                    errors.push_at(at(&base, "earned_on"), kind, msg);
                    None
                }
            },
            Some(_) => {
                errors.push_at(at(&base, "earned_on"), "date_type", "Input should be a valid date");
                None
            }
        };
        if let (Some(p), Some(r), Some(c), Some(e)) = (points, reason, category, earned_on) {
            parsed = Some((p, r, c, e));
        }
    }
    errors.finish()?;
    let (Some(member_id), Some((points, reason, category, earned_on))) = (id, parsed) else { unreachable!("checked above") };
    if points == 0.0 {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "zero_points", "An adjustment needs points."));
    }
    let mut tx = state.pool.begin().await?;
    view(&mut tx, member_id, false).await?;
    let now = Utc::now();
    let earned_at = earned_on.map(|d| d.and_time(NaiveTime::MIN).and_utc());
    if earned_at.is_some_and(|at| at > now) {
        return Err(error(StatusCode::UNPROCESSABLE_ENTITY, "future_date", "An adjustment can't be earned in the future."));
    }
    let reason = py_strip(&reason).to_owned();
    sqlx::query(
        "INSERT INTO contribution_entry (member_id, kind, points, earned_at, reason, category, actor_id) \
         VALUES ($1, 'adjustment', $2::numeric, $3, $4, $5, $6)",
    )
    .bind(member_id)
    .bind(contribution::float_text(points))
    .bind(earned_at.unwrap_or(now))
    .bind(&reason)
    .bind(&category)
    .bind(authed.user.id)
    .execute(&mut *tx)
    .await?;
    let member = user(&mut tx, member_id).await?;
    let mut details = Map::new();
    details.insert("points".into(), json!(points));
    details.insert("reason".into(), json!(reason));
    details.insert("category".into(), json!(category));
    details.insert("earned_on".into(), json!(earned_on.map(|d| d.to_string())));
    activity::record(&mut tx, Some(&authed.user), "contribution.adjusted", Target::member(&member), details).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    let v = view(&mut db, member_id, false).await?;
    Ok(Json(member_out(&mut db, v, false).await?))
}

async fn user(db: &mut sqlx::PgConnection, id: i64) -> ApiResult<User> {
    User::by_id(db, id).await?.ok_or_else(ApiError::not_found)
}

async fn set_points(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, mut errors): PathId,
    body: Bytes,
) -> ApiResult<Json<MemberOut>> {
    let value = json_body(&body)?;
    let base = loc(&["body"]);
    let mut parsed = None;
    if let Some(obj) = pyval::model(&mut errors, &base, &value) {
        let points = pyval::required(&mut errors, &base, obj, "points")
            .and_then(|v| pyval::float(&mut errors, &at(&base, "points"), v, Some(0), Some(100_000)));
        let reason = reason(&mut errors, &base, obj);
        if let (Some(p), Some(r)) = (points, reason) {
            parsed = Some((p, r));
        }
    }
    errors.finish()?;
    let (Some(entry_id), Some((points, reason))) = (id, parsed) else { unreachable!("checked above") };
    let reason = py_strip(&reason).to_owned();
    let mut tx = state.pool.begin().await?;
    let entry: Option<(i64, String, Option<f64>, Option<i64>)> = sqlx::query_as(
        "SELECT member_id, kind, points::float8, claim_id FROM contribution_entry WHERE id = $1 FOR UPDATE",
    )
    .bind(entry_id)
    .fetch_optional(&mut *tx)
    .await?;
    let Some((member_id, _, before, claim_id)) = entry.filter(|e| e.1 == "claim") else {
        return Err(error(StatusCode::NOT_FOUND, "not_found", "No such claim entry."));
    };
    sqlx::query(
        "UPDATE contribution_entry SET points = $2::numeric, reason = $3, actor_id = $4, updated_at = now() WHERE id = $1",
    )
    .bind(entry_id)
    .bind(contribution::float_text(points))
    .bind(&reason)
    .bind(authed.user.id)
    .execute(&mut *tx)
    .await?;
    let claim: Option<Claim> =
        sqlx::query_as(&format!("SELECT {} FROM claim WHERE id = $1", crate::claiming::CLAIM_COLUMNS))
            .bind(claim_id)
            .fetch_optional(&mut *tx)
            .await?;
    // The activity shows the points as sent, before the column rounds them.
    let member = user(&mut tx, member_id).await?;
    let mut details = Map::new();
    details.insert("claim".into(), json!(claim.as_ref().map(|c| activity::claim_target(c).label)));
    details.insert("changes".into(), json!({"points": [before, points]}));
    details.insert("reason".into(), json!(reason));
    activity::record(&mut tx, Some(&authed.user), "contribution.value_set", Target::member(&member), details).await?;
    tx.commit().await?;
    let mut db = state.pool.acquire().await?;
    let mut v = view(&mut db, member_id, false).await?;
    // The Python core's session still holds the entry it changed, so its
    // response shows the points as sent, not as the column rounded them (the
    // totals, summed in SQL, are rounded).
    for e in v.entries.iter_mut().filter(|e| e.entry.id == entry_id) {
        e.entry.points = Some(points);
    }
    Ok(Json(member_out(&mut db, v, false).await?))
}

#[derive(Serialize)]
struct RecomputeOut {
    changed: i64,
}

async fn recompute(
    _: Enabled,
    State(state): State<AppState>,
    Manager(authed): Manager,
    PathId(id, errors): PathId,
) -> ApiResult<Json<RecomputeOut>> {
    errors.finish()?;
    let member_id = id.unwrap_or_default();
    let mut tx = state.pool.begin().await?;
    view(&mut tx, member_id, false).await?;
    let changed = contribution::recompute_member(&mut tx, member_id).await?;
    let member = user(&mut tx, member_id).await?;
    let details = Map::from_iter([("changed".to_owned(), json!(changed))]);
    activity::record(&mut tx, Some(&authed.user), "contribution.recomputed", Target::member(&member), details).await?;
    tx.commit().await?;
    Ok(Json(RecomputeOut { changed }))
}
