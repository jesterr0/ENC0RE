//! Contribution points for completed claims (the Python core's
//! `enc0re.contribution`). Off by default (`contribution.enabled`). When on,
//! completing a claim writes one ledger entry in the completion's
//! transaction; the unique claim_id makes a replayed completion award nothing.

use serde::Deserialize;
use sqlx::PgConnection;

use crate::claiming::Claim;
use crate::settings;

#[derive(Clone, Debug, Deserialize)]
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
fn float_text(value: f64) -> String {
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
    let round_up = settings::truthy(&settings::get(&mut *db, "contribution.round_up_seasons").await?);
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

