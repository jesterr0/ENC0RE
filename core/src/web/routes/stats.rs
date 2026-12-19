//! Group stats page (the Python core's `enc0re.web.routes.stats`,
//! docs/scope/stats.md). Every signed-in member; per-member contribution
//! points only for managers with the module on.

use axum::extract::{RawQuery, State};
use axum::http::StatusCode;
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;

use crate::contribution;
use crate::error::{ApiError, ApiResult, ValidationErrors};
use crate::stats::{self, Failure, Month};
use crate::time::Ts;
use crate::web::AppState;
use crate::web::session::CurrentUser;

pub fn router() -> Router<AppState> {
    Router::new().route("/stats", get(get_stats))
}

#[derive(Serialize)]
struct TotalsOut {
    releases: i64,
    movies: i64,
    seasons: i64,
    episodes: i64,
    members_completed: i64,
    active_claims: i64,
    active_members: i64,
}

#[derive(Serialize)]
struct MonthOut {
    month: String,
    releases: i64,
    movies: i64,
    seasons: i64,
    episodes: i64,
}

#[derive(Serialize)]
struct MemberOut {
    id: i64,
    username: String,
    active: bool,
    movies: i64,
    seasons: i64,
    episodes: i64,
    last_completed_at: Option<Ts>,
    /// Present only for managers with the contribution module on.
    points: Option<f64>,
    points_all_time: Option<f64>,
}

#[derive(Serialize)]
struct StatsOut {
    start: String,
    end: String,
    totals: TotalsOut,
    months: Vec<MonthOut>,
    members: Vec<MemberOut>,
    years: Vec<i32>,
    points: bool,
}

fn fmt(m: Month) -> String {
    format!("{:04}-{:02}", m.0, m.1)
}

fn refused(e: stats::StatsError) -> ApiError {
    ApiError::new(StatusCode::UNPROCESSABLE_ENTITY, e.0)
}

/// Releases and completions per month and per member, `from`..`to` (YYYY-MM,
/// UTC months, both included). Default: the last 12 months.
async fn get_stats(
    State(state): State<AppState>,
    CurrentUser(authed): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<StatsOut>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let (start, end) = (one("from"), one("to"));
    let mut errors = ValidationErrors::default();
    for (name, value) in [("from", &start), ("to", &end)] {
        if value.as_ref().is_some_and(|v| v.chars().count() > 7) {
            errors.push(&["query", name], "string_too_long", "String should have at most 7 characters");
        }
    }
    errors.finish()?;

    let (default_start, default_end) = stats::default_range();
    let lo = match start.as_deref().filter(|s| !s.is_empty()) {
        Some(s) => Some(stats::parse_month(s).map_err(refused)?),
        None => None,
    };
    let hi = match end.as_deref().filter(|s| !s.is_empty()) {
        Some(s) => stats::parse_month(s).map_err(refused)?,
        None => default_end,
    };
    let has_end = end.as_deref().is_some_and(|s| !s.is_empty());
    let lo = lo.unwrap_or(if has_end { stats::add_months(hi, -11) } else { default_start });

    let mut db = state.pool.acquire().await?;
    let with_points = authed.user.is_staff() && contribution::enabled(&mut db).await?;
    let result = match stats::compute(&mut db, lo, hi, with_points).await {
        Ok(result) => result,
        Err(Failure::Refused(e)) => return Err(refused(e)),
        Err(Failure::Db(e)) => return Err(e.into()),
    };
    let t = result.totals;
    Ok(Json(StatsOut {
        start: fmt(result.start),
        end: fmt(result.end),
        totals: TotalsOut {
            releases: t.releases,
            movies: t.movies,
            seasons: t.seasons,
            episodes: t.episodes,
            members_completed: t.members_completed,
            active_claims: t.active_claims,
            active_members: t.active_members,
        },
        months: result
            .months
            .into_iter()
            .map(|(m, s)| MonthOut {
                month: fmt(m),
                releases: s.releases,
                movies: s.movies,
                seasons: s.seasons,
                episodes: s.episodes,
            })
            .collect(),
        members: result
            .members
            .into_iter()
            .map(|p| MemberOut {
                id: p.id,
                username: p.username,
                active: p.active,
                movies: p.movies,
                seasons: p.seasons,
                episodes: p.episodes,
                last_completed_at: p.last_completed_at,
                points: p.points,
                points_all_time: p.points_all_time,
            })
            .collect(),
        years: result.years,
        points: with_points,
    }))
}
