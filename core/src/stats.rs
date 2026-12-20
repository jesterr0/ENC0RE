//! Group stats (the Python core's `enc0re.stats`, docs/scope/stats.md):
//! releases and completions per month and per member, computed on each
//! request from `claim`, `release` and, when the contribution module is on,
//! `contribution_entry`.
//!
//! Months are calendar months in UTC. A completion is a claim in state
//! `completed`, at `closed_at`. A release is a `release` row, at
//! `coalesce(published_at, first_seen_at)`. A completed season's episodes come
//! from its contribution entry (the count taken at completion), else the
//! catalog's current count, else zero.

use std::collections::{BTreeMap, HashMap};

use chrono::{DateTime, Datelike, TimeZone, Utc};
use sqlx::PgConnection;

use crate::releases::counts_sql;
use crate::time::Ts;
use crate::web::pyval::py_repr;
use crate::web::pyval::py_int;

/// A month as (year, month).
pub type Month = (i32, u32);

pub const MAX_MONTHS: usize = 600;

/// Why a range was refused: the message the page shows.
pub struct StatsError(pub String);

/// `YYYY-MM`, read as Python's `int()` reads each part.
pub fn parse_month(value: &str) -> Result<Month, StatsError> {
    let bad = || StatsError(format!("Not a month (YYYY-MM): {}.", py_repr(value)));
    let parts: Vec<&str> = value.split('-').collect();
    let [year, month] = parts[..] else { return Err(bad()) };
    if year.chars().count() != 4 || month.chars().count() != 2 {
        return Err(bad());
    }
    let (Some(y), Some(m)) = (py_int(year), py_int(month)) else { return Err(bad()) };
    if !(1..=12).contains(&m) || y < 1 {
        return Err(bad());
    }
    Ok((y as i32, m as u32))
}

pub fn add_months(m: Month, n: i32) -> Month {
    let index = m.0 * 12 + (m.1 as i32 - 1) + n;
    (index.div_euclid(12), (index.rem_euclid(12) + 1) as u32)
}

fn month_start(m: Month) -> Option<DateTime<Utc>> {
    Utc.with_ymd_and_hms(m.0, m.1, 1, 0, 0, 0).single()
}

pub fn months_between(start: Month, end: Month) -> Vec<Month> {
    let mut out = Vec::new();
    let mut m = start;
    while m <= end {
        out.push(m);
        m = add_months(m, 1);
    }
    out
}

/// The last 12 months, this one included.
pub fn default_range() -> (Month, Month) {
    let today = Utc::now().date_naive();
    let end = (today.year(), today.month());
    (add_months(end, -11), end)
}

#[derive(Default)]
pub struct MonthStats {
    pub releases: i64,
    pub movies: i64,
    pub seasons: i64,
    pub episodes: i64,
}

pub struct MemberStats {
    pub id: i64,
    pub username: String,
    pub active: bool,
    pub movies: i64,
    pub seasons: i64,
    pub episodes: i64,
    pub last_completed_at: Option<Ts>,
    pub points: Option<f64>,
    pub points_all_time: Option<f64>,
}

impl MemberStats {
    fn completions(&self) -> i64 {
        self.movies + self.seasons
    }
}

pub struct Totals {
    pub releases: i64,
    pub movies: i64,
    pub seasons: i64,
    pub episodes: i64,
    pub members_completed: i64,
    pub active_claims: i64,
    pub active_members: i64,
}

pub struct Stats {
    pub start: Month,
    pub end: Month,
    pub totals: Totals,
    pub months: Vec<(Month, MonthStats)>,
    pub members: Vec<MemberStats>,
    pub years: Vec<i32>,
}

pub enum Failure {
    Refused(StatsError),
    Db(sqlx::Error),
}

impl From<sqlx::Error> for Failure {
    fn from(e: sqlx::Error) -> Self {
        Failure::Db(e)
    }
}

/// The release time and the condition that a release still counts, for SQL.
fn release_at() -> &'static str {
    "coalesce(r.published_at, r.first_seen_at)"
}

pub async fn compute(db: &mut PgConnection, start: Month, end: Month, with_points: bool) -> Result<Stats, Failure> {
    if start > end {
        return Err(Failure::Refused(StatsError("The range starts after it ends.".into())));
    }
    if months_between(start, end).len() > MAX_MONTHS {
        return Err(Failure::Refused(StatsError(format!("The range is longer than {MAX_MONTHS} months."))));
    }
    let (Some(lo), Some(hi)) = (month_start(start), month_start(add_months(end, 1))) else {
        return Err(Failure::Refused(StatsError("The range is out of bounds.".into())));
    };
    let mut months: BTreeMap<Month, MonthStats> =
        months_between(start, end).into_iter().map(|m| (m, MonthStats::default())).collect();

    // Completions, grouped by month, member and media type.
    let rows: Vec<(i32, i32, i64, String, i64, Option<i64>)> = sqlx::query_as(
        "SELECT extract(year FROM timezone('UTC', c.closed_at))::int, \
                extract(month FROM timezone('UTC', c.closed_at))::int, \
                c.member_id, c.media_type, count(*), \
                sum(CASE WHEN c.media_type = 'tv' THEN coalesce(e.episodes, s.episode_count, 0) ELSE 0 END)::bigint \
         FROM claim c \
         LEFT JOIN contribution_entry e ON e.claim_id = c.id AND e.kind = 'claim' \
         LEFT JOIN catalog_season s ON s.series_id = c.tmdb_id AND s.season_number = c.season_number \
         WHERE c.state = 'completed' AND c.closed_at >= $1 AND c.closed_at < $2 \
         GROUP BY 1, 2, c.member_id, c.media_type",
    )
    .bind(lo)
    .bind(hi)
    .fetch_all(&mut *db)
    .await?;

    let mut members: HashMap<i64, MemberStats> = HashMap::new();
    let person = |id: i64, username: String, active: bool| MemberStats {
        id,
        username,
        active,
        movies: 0,
        seasons: 0,
        episodes: 0,
        last_completed_at: None,
        points: None,
        points_all_time: None,
    };
    let active: Vec<(i64, String)> = sqlx::query_as("SELECT id, username FROM app_user WHERE is_active")
        .fetch_all(&mut *db)
        .await?;
    for (id, username) in active {
        members.insert(id, person(id, username, true));
    }
    let missing: Vec<i64> = rows.iter().map(|r| r.2).filter(|id| !members.contains_key(id)).collect();
    if !missing.is_empty() {
        let others: Vec<(i64, String, bool)> =
            sqlx::query_as("SELECT id, username, is_active FROM app_user WHERE id = ANY($1)")
                .bind(&missing)
                .fetch_all(&mut *db)
                .await?;
        for (id, username, is_active) in others {
            members.insert(id, person(id, username, is_active));
        }
    }

    for (y, m, member_id, media_type, count, eps) in rows {
        let eps = eps.unwrap_or(0);
        let (Some(bucket), Some(p)) = (months.get_mut(&(y, m as u32)), members.get_mut(&member_id)) else { continue };
        if media_type == "movie" {
            bucket.movies += count;
            p.movies += count;
        } else {
            bucket.seasons += count;
            p.seasons += count;
        }
        bucket.episodes += eps;
        p.episodes += eps;
    }

    let ids: Vec<i64> = members.keys().copied().collect();
    let last: Vec<(i64, Option<Ts>)> = sqlx::query_as(
        "SELECT member_id, max(closed_at) FROM claim WHERE state = 'completed' AND member_id = ANY($1) GROUP BY member_id",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await?;
    for (member_id, at) in last {
        if let Some(p) = members.get_mut(&member_id) {
            p.last_completed_at = at;
        }
    }

    // Releases, by publication (or first sighting) month.
    let at = release_at();
    let released: Vec<(i32, i32, i64)> = sqlx::query_as(&format!(
        "SELECT extract(year FROM timezone('UTC', {at}))::int, extract(month FROM timezone('UTC', {at}))::int, count(*) \
         FROM release r WHERE {at} >= $1 AND {at} < $2 AND {} GROUP BY 1, 2",
        counts_sql("r")
    ))
    .bind(lo)
    .bind(hi)
    .fetch_all(&mut *db)
    .await?;
    for (y, m, count) in released {
        if let Some(bucket) = months.get_mut(&(y, m as u32)) {
            bucket.releases += count;
        }
    }

    if with_points {
        let in_range: HashMap<i64, Option<f64>> = sqlx::query_as::<_, (i64, Option<f64>)>(
            "SELECT member_id, sum(points)::float8 FROM contribution_entry \
             WHERE earned_at >= $1 AND earned_at < $2 GROUP BY member_id",
        )
        .bind(lo)
        .bind(hi)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect();
        let all_time: HashMap<i64, Option<f64>> = sqlx::query_as::<_, (i64, Option<f64>)>(
            "SELECT member_id, sum(points)::float8 FROM contribution_entry GROUP BY member_id",
        )
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect();
        for p in members.values_mut() {
            p.points = Some(in_range.get(&p.id).copied().flatten().unwrap_or(0.0));
            p.points_all_time = Some(all_time.get(&p.id).copied().flatten().unwrap_or(0.0));
        }
    }

    let mut people: Vec<MemberStats> = members.into_values().collect();
    people.sort_by_cached_key(|p| (-p.completions(), -p.episodes, p.username.to_lowercase()));
    let month_list: Vec<(Month, MonthStats)> = months.into_iter().collect();
    let active_claims: i64 =
        sqlx::query_scalar("SELECT count(*) FROM claim WHERE state = 'active'").fetch_one(&mut *db).await?;
    let totals = Totals {
        releases: month_list.iter().map(|(_, m)| m.releases).sum(),
        movies: month_list.iter().map(|(_, m)| m.movies).sum(),
        seasons: month_list.iter().map(|(_, m)| m.seasons).sum(),
        episodes: month_list.iter().map(|(_, m)| m.episodes).sum(),
        members_completed: people.iter().filter(|p| p.completions() > 0).count() as i64,
        active_claims,
        active_members: people.iter().filter(|p| p.active).count() as i64,
    };
    Ok(Stats { start, end, totals, months: month_list, members: people, years: years(db).await? })
}

/// Years with a completion or a release, newest first.
pub async fn years(db: &mut PgConnection) -> sqlx::Result<Vec<i32>> {
    let at = release_at();
    let mut rows: Vec<i32> = sqlx::query_scalar::<_, Option<i32>>(&format!(
        "SELECT extract(year FROM timezone('UTC', closed_at))::int FROM claim WHERE state = 'completed' \
         UNION SELECT extract(year FROM timezone('UTC', {at}))::int FROM release r WHERE {}",
        counts_sql("r")
    ))
    .fetch_all(db)
    .await?
    .into_iter()
    .flatten()
    .collect();
    rows.sort_unstable_by(|a, b| b.cmp(a));
    rows.dedup();
    Ok(rows)
}
