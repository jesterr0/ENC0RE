//! Contribution points for completed claims (the Python core's
//! `enc0re.contribution`). Off by default (`contribution.enabled`). When on,
//! completing a claim writes one ledger entry in the completion's
//! transaction; the unique claim_id makes a replayed completion award nothing.

use chrono::{Duration, Utc};
use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgConnection};

use crate::claiming::{CLAIM_COLUMNS, Claim};
use crate::settings;
use crate::time::Ts;

pub const STATUS_ORDER: [&str; 4] = ["below", "at_risk", "new", "on_track"];

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Rule {
    pub label: String,
    /// Variant attribute (or qualifier) values the claim's key must contain.
    #[serde(default, rename = "match")]
    pub matches: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub movie: Option<f64>,
    #[serde(default)]
    pub episode: Option<f64>,
}

impl Rule {
    pub fn fits(&self, variant_key: &str) -> bool {
        let pairs: Vec<&str> = variant_key.split('|').collect();
        self.matches.iter().all(|(k, v)| pairs.contains(&format!("{k}={v}").as_str()))
    }
}

pub async fn current_rules(db: &mut PgConnection) -> sqlx::Result<Vec<Rule>> {
    let value = settings::get(db, "contribution.rules").await?;
    Ok(serde_json::from_value(value).unwrap_or_default())
}

pub async fn round_up(db: &mut PgConnection) -> sqlx::Result<bool> {
    Ok(settings::truthy(&settings::get(db, "contribution.round_up_seasons").await?))
}

pub async fn enabled(db: &mut PgConnection) -> sqlx::Result<bool> {
    settings::get_bool(db, "contribution.enabled").await
}

pub async fn episode_count(db: &mut PgConnection, tmdb_id: i64, season_number: i32) -> sqlx::Result<Option<i32>> {
    let count: Option<Option<i32>> = sqlx::query_scalar(
        "SELECT episode_count FROM catalog_season WHERE series_id = $1 AND season_number = $2",
    )
    .bind(tmdb_id)
    .bind(season_number)
    .fetch_optional(db)
    .await?;
    Ok(count.flatten())
}

pub struct Points {
    /// As text, rounded to cents; None: a season without an episode count.
    pub points: Option<String>,
    pub episodes: Option<i32>,
    pub rule: String,
}

/// Python's `str(float)` for a value that came from JSON.
pub fn float_text(value: f64) -> String {
    if value.fract() == 0.0 && value.abs() < 1e16 { format!("{value:.1}") } else { value.to_string() }
}

/// What a claim on this work is worth under the first fitting rule.
pub async fn value_of(
    db: &mut PgConnection,
    media_type: &str,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: &str,
    rules: &[Rule],
    round_up: bool,
) -> sqlx::Result<Option<Points>> {
    let movie = media_type == "movie";
    let Some(rule) = rules.iter().find(|r| r.fits(variant_key) && if movie { r.movie.is_some() } else { r.episode.is_some() })
    else {
        return Ok(None);
    };
    if movie {
        return Ok(Some(Points { points: rule.movie.map(float_text), episodes: None, rule: rule.label.clone() }));
    }
    let episodes = match season_number {
        Some(n) => episode_count(db, tmdb_id, n).await?,
        None => None,
    };
    let Some(episodes) = episodes.filter(|e| *e != 0) else {
        return Ok(Some(Points { points: None, episodes: None, rule: rule.label.clone() }));
    };
    let mut total = rule.episode.unwrap_or_default() * f64::from(episodes);
    if round_up {
        total = total.ceil();
    }
    Ok(Some(Points { points: Some(format!("{total:.2}")), episodes: Some(episodes), rule: rule.label.clone() }))
}

/// The completed claim's entry, in the caller's transaction. False when the
/// module is off or the claim already has one.
pub async fn award(db: &mut PgConnection, claim: &Claim) -> sqlx::Result<bool> {
    if !enabled(db).await? {
        return Ok(false);
    }
    let rules = current_rules(db).await?;
    let round_up = round_up(db).await?;
    let Some(v) = value_of(db, &claim.media_type, claim.tmdb_id, claim.season_number, &claim.variant_key, &rules, round_up).await?
    else {
        return Ok(false);
    };
    let inserted: Option<i64> = sqlx::query_scalar(
        "INSERT INTO contribution_entry (member_id, kind, claim_id, points, episodes, rule, earned_at) \
         VALUES ($1, 'claim', $2, $3::numeric, $4, $5, coalesce($6, now())) \
         ON CONFLICT (claim_id) DO NOTHING RETURNING id",
    )
    .bind(claim.member_id)
    .bind(claim.id)
    .bind(v.points)
    .bind(v.episodes)
    .bind(v.rule)
    .bind(claim.closed_at)
    .fetch_optional(db)
    .await?;
    Ok(inserted.is_some())
}


/// Entries for completed claims that have none, under the current rules.
pub async fn backfill(db: &mut PgConnection) -> sqlx::Result<i64> {
    let rules = current_rules(db).await?;
    let round_up = round_up(db).await?;
    let claims: Vec<Claim> = sqlx::query_as(&format!(
        "SELECT {} FROM claim c LEFT JOIN contribution_entry e ON e.claim_id = c.id \
         WHERE c.state = 'completed' AND e.id IS NULL ORDER BY c.id",
        CLAIM_COLUMNS.split(", ").map(|c| format!("c.{}", c.trim())).collect::<Vec<_>>().join(", ")
    ))
    .fetch_all(&mut *db)
    .await?;
    let mut created = 0;
    for claim in claims {
        let Some(v) = value_of(db, &claim.media_type, claim.tmdb_id, claim.season_number, &claim.variant_key, &rules, round_up).await?
        else {
            continue;
        };
        let inserted: Option<i64> = sqlx::query_scalar(
            "INSERT INTO contribution_entry (member_id, kind, claim_id, points, episodes, rule, earned_at) \
             VALUES ($1, 'claim', $2, $3::numeric, $4, $5, $6) ON CONFLICT (claim_id) DO NOTHING RETURNING id",
        )
        .bind(claim.member_id)
        .bind(claim.id)
        .bind(v.points)
        .bind(v.episodes)
        .bind(v.rule)
        .bind(claim.closed_at.unwrap_or(claim.created_at))
        .fetch_optional(&mut *db)
        .await?;
        created += i64::from(inserted.is_some());
    }
    Ok(created)
}

/// Value the member's claim entries again under the current rules. An entry
/// the rules still can't value keeps the points a manager set.
pub async fn recompute_member(db: &mut PgConnection, member_id: i64) -> sqlx::Result<i64> {
    let rules = current_rules(db).await?;
    let round_up = round_up(db).await?;
    #[derive(FromRow)]
    struct Row {
        entry_id: i64,
        points: Option<f64>,
        episodes: Option<i32>,
        rule: Option<String>,
        media_type: String,
        tmdb_id: i64,
        season_number: Option<i32>,
        variant_key: String,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT e.id AS entry_id, e.points::float8 AS points, e.episodes, e.rule, \
                c.media_type, c.tmdb_id, c.season_number, c.variant_key \
         FROM contribution_entry e JOIN claim c ON c.id = e.claim_id WHERE e.member_id = $1 FOR UPDATE OF e",
    )
    .bind(member_id)
    .fetch_all(&mut *db)
    .await?;
    let mut changed = 0;
    for row in rows {
        let Some(v) = value_of(db, &row.media_type, row.tmdb_id, row.season_number, &row.variant_key, &rules, round_up).await?
        else {
            continue;
        };
        let new_points = v.points.as_deref().and_then(|p| p.parse::<f64>().ok());
        let same_points = new_points.is_none() || new_points == row.points;
        if same_points && v.episodes == row.episodes && Some(&v.rule) == row.rule.as_ref() {
            continue;
        }
        sqlx::query(
            "UPDATE contribution_entry SET points = coalesce($2::numeric, points), episodes = $3, rule = $4, \
             updated_at = now() WHERE id = $1",
        )
        .bind(row.entry_id)
        .bind(v.points)
        .bind(v.episodes)
        .bind(v.rule)
        .execute(&mut *db)
        .await?;
        changed += 1;
    }
    Ok(changed)
}

// ---------------------------------------------------------------- standing

pub struct Settings {
    pub window: Duration,
    pub warning: Duration,
    pub grace: Duration,
    pub minimum: Option<f64>,
}

impl Settings {
    pub async fn load(db: &mut PgConnection) -> sqlx::Result<Self> {
        let days = |v: serde_json::Value| Duration::days(v.as_i64().unwrap_or_default());
        Ok(Self {
            window: days(settings::get(&mut *db, "contribution.window_days").await?),
            warning: days(settings::get(&mut *db, "contribution.warning_days").await?),
            grace: days(settings::get(&mut *db, "contribution.grace_days").await?),
            minimum: settings::get(&mut *db, "contribution.minimum").await?.as_f64(),
        })
    }
}

#[derive(Clone, Debug)]
pub struct Summary {
    pub member_id: i64,
    pub username: String,
    pub joined_at: Ts,
    pub active: f64,
    pub all_time: f64,
    /// Active points that fall off within the warning days.
    pub falling: f64,
    pub last_completion: Option<Ts>,
    pub needs_value: i64,
    pub status: &'static str,
    /// The member's own minimum (a label's override, else the site-wide one).
    pub minimum: Option<f64>,
    /// An exempt label: always on track.
    pub exempt: bool,
    /// The minimum came from a label (else from the site-wide setting).
    pub label_minimum: bool,
}

pub fn status_of(active: f64, falling: f64, joined_at: Ts, minimum: Option<f64>, grace: Duration, now: Ts, exempt: bool) -> &'static str {
    let Some(minimum) = minimum.filter(|_| !exempt) else { return "on_track" };
    if active >= minimum && active - falling >= minimum {
        return "on_track";
    }
    if *joined_at > *now - grace {
        return "new";
    }
    if active < minimum { "below" } else { "at_risk" }
}

/// Every active member's points and status (or one member's), in one query.
/// An entry is active while `earned_at > now - window`; it falls off within
/// the warning days when `earned_at + window <= now + warning`.
pub async fn summaries(db: &mut PgConnection, member_id: Option<i64>, now: Ts) -> sqlx::Result<Vec<Summary>> {
    let s = Settings::load(db).await?;
    let cutoff = *now - s.window;
    let warn_cutoff = *now - s.window + s.warning;
    #[derive(FromRow)]
    struct Row {
        id: i64,
        username: String,
        created_at: Ts,
        active: f64,
        all_time: f64,
        falling: f64,
        last_completion: Option<Ts>,
        needs_value: i32,
        min_points: Option<f64>,
        exempt: bool,
    }
    let rows: Vec<Row> = sqlx::query_as(
        "SELECT u.id, u.username, u.created_at, \
                coalesce(sum(CASE WHEN e.earned_at > $1 THEN coalesce(e.points, 0) ELSE 0 END), 0)::float8 AS active, \
                coalesce(sum(coalesce(e.points, 0)), 0)::float8 AS all_time, \
                coalesce(sum(CASE WHEN e.earned_at > $1 AND e.earned_at <= $2 THEN coalesce(e.points, 0) ELSE 0 END), 0)::float8 \
                    AS falling, \
                max(CASE WHEN e.kind = 'claim' THEN e.earned_at END) AS last_completion, \
                (count(e.id) FILTER (WHERE e.kind = 'claim' AND e.points IS NULL))::int AS needs_value, \
                lab.min_points::float8 AS min_points, coalesce(lab.exempt, false) AS exempt \
         FROM app_user u \
         LEFT JOIN contribution_entry e ON e.member_id = u.id \
         LEFT JOIN (SELECT a.user_id, min(l.min_points) AS min_points, bool_or(l.exempt) AS exempt \
                    FROM member_label_assignment a JOIN member_label l ON l.id = a.label_id GROUP BY a.user_id) lab \
                ON lab.user_id = u.id \
         WHERE u.is_active IS true AND ($3::bigint IS NULL OR u.id = $3) \
         GROUP BY u.id, lab.min_points, lab.exempt ORDER BY lower(u.username)",
    )
    .bind(cutoff)
    .bind(warn_cutoff)
    .bind(member_id)
    .fetch_all(db)
    .await?;
    Ok(rows
        .into_iter()
        .map(|r| {
            let minimum = if r.exempt { None } else { r.min_points.or(s.minimum) };
            Summary {
                member_id: r.id,
                username: r.username,
                joined_at: r.created_at,
                active: r.active,
                all_time: r.all_time,
                falling: r.falling,
                last_completion: r.last_completion,
                needs_value: i64::from(r.needs_value),
                status: status_of(r.active, r.falling, r.created_at, minimum, s.grace, now, r.exempt),
                minimum,
                exempt: r.exempt,
                label_minimum: !r.exempt && r.min_points.is_some(),
            }
        })
        .collect())
}

/// Store each member's status; a change resets their notice. Run by the
/// worker, and after the settings change. Returns how many changed.
pub async fn refresh_standings(db: &mut PgConnection, now: Ts) -> sqlx::Result<usize> {
    if !enabled(db).await? {
        return Ok(0);
    }
    let mut changed = 0;
    let stored: std::collections::HashMap<i64, String> =
        sqlx::query_as::<_, (i64, String)>("SELECT member_id, status FROM contribution_standing")
            .fetch_all(&mut *db)
            .await?
            .into_iter()
            .collect();
    for summary in summaries(db, None, now).await? {
        if stored.get(&summary.member_id).map(String::as_str) == Some(summary.status) {
            continue;
        }
        changed += 1;
        sqlx::query(
            "INSERT INTO contribution_standing (member_id, status, since, notice_dismissed) VALUES ($1, $2, $3, false) \
             ON CONFLICT (member_id) DO UPDATE SET status = excluded.status, since = excluded.since, notice_dismissed = false",
        )
        .bind(summary.member_id)
        .bind(summary.status)
        .bind(now)
        .execute(&mut *db)
        .await?;
    }
    Ok(changed)
}

/// The member's undismissed notice: their stored status is at risk or below.
pub async fn notice(db: &mut PgConnection, member_id: i64) -> sqlx::Result<Option<(String, Ts)>> {
    sqlx::query_as(
        "SELECT status, since FROM contribution_standing \
         WHERE member_id = $1 AND status IN ('at_risk', 'below') AND notice_dismissed IS false",
    )
    .bind(member_id)
    .fetch_optional(db)
    .await
}

pub async fn dismiss_notice(db: &mut PgConnection, member_id: i64) -> sqlx::Result<()> {
    sqlx::query("UPDATE contribution_standing SET notice_dismissed = true WHERE member_id = $1")
        .bind(member_id)
        .execute(db)
        .await?;
    Ok(())
}

// ---------------------------------------------------------------- one member's detail

#[derive(FromRow)]
pub struct Entry {
    pub id: i64,
    pub kind: String,
    pub points: Option<f64>,
    pub episodes: Option<i32>,
    pub rule: Option<String>,
    pub earned_at: Ts,
    pub reason: Option<String>,
    pub category: Option<String>,
    pub actor: Option<String>,
    pub claim_id: Option<i64>,
    pub title_snapshot: Option<String>,
    pub media_type: Option<String>,
    pub tmdb_id: Option<i64>,
    pub season_number: Option<i32>,
    pub variant_key: Option<String>,
}

pub struct EntryView {
    pub entry: Entry,
    pub falls_off_at: Ts,
    pub active: bool,
}

pub struct MemberView {
    pub summary: Summary,
    pub entries: Vec<EntryView>,
    pub pending: Vec<(Claim, Points)>,
}

/// Points, status, entries (active ones and those needing a value; every one
/// with `include_old`) and the active claims' pending value.
pub async fn member_view(db: &mut PgConnection, member_id: i64, include_old: bool) -> sqlx::Result<Option<MemberView>> {
    let now = Ts(Utc::now());
    let Some(summary) = summaries(db, Some(member_id), now).await?.into_iter().next() else { return Ok(None) };
    let window = Settings::load(db).await?.window;
    let entries: Vec<Entry> = sqlx::query_as(
        "SELECT e.id, e.kind, e.points::float8 AS points, e.episodes, e.rule, e.earned_at, e.reason, e.category, \
                a.username AS actor, c.id AS claim_id, c.title_snapshot, c.media_type, c.tmdb_id, c.season_number, \
                c.variant_key \
         FROM contribution_entry e LEFT JOIN claim c ON c.id = e.claim_id LEFT JOIN app_user a ON a.id = e.actor_id \
         WHERE e.member_id = $1 AND ($2 OR e.earned_at > $3 OR e.points IS NULL) \
         ORDER BY e.earned_at DESC, e.id DESC",
    )
    .bind(member_id)
    .bind(include_old)
    .bind(*now - window)
    .fetch_all(&mut *db)
    .await?;
    let entries = entries
        .into_iter()
        .map(|entry| {
            let falls = Ts(*entry.earned_at + window);
            EntryView { active: falls > now, falls_off_at: falls, entry }
        })
        .collect();
    let rules = current_rules(db).await?;
    let round_up = round_up(db).await?;
    let claims: Vec<Claim> =
        sqlx::query_as(&format!("SELECT {CLAIM_COLUMNS} FROM claim WHERE member_id = $1 AND state = 'active' ORDER BY created_at"))
            .bind(member_id)
            .fetch_all(&mut *db)
            .await?;
    let mut pending = Vec::new();
    for claim in claims {
        if let Some(v) = value_of(db, &claim.media_type, claim.tmdb_id, claim.season_number, &claim.variant_key, &rules, round_up).await? {
            pending.push((claim, v));
        }
    }
    Ok(Some(MemberView { summary, entries, pending }))
}
