//! The group's recorded releases (the Python core's `enc0re.releases`).
//!
//! A release is "seen on" a source when one of that source's live sightings
//! points at it and a manager hasn't dismissed that sighting. A release counts
//! (Browse, Suggestions, the claim form, lists, stats) only while it has a live
//! sighting; releases recorded before sightings existed have none and keep
//! counting. `counts_sql` is the one definition.

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::variants::current_profile;

/// SQL condition: the release aliased `alias` still counts.
pub fn counts_sql(alias: &str) -> String {
    format!(
        "(NOT EXISTS (SELECT 1 FROM sighting ws WHERE ws.release_id = {alias}.id \
         AND ws.withdrawn_at IS NOT NULL) \
         OR EXISTS (SELECT 1 FROM sighting ls WHERE ls.release_id = {alias}.id \
         AND ls.withdrawn_at IS NULL))"
    )
}

/// Sightings in these states never show as "seen on".
pub const HIDDEN_SEEN_ON_STATES: &str = "('pending', 'dismissed')";

#[derive(Clone, Debug, Serialize)]
pub struct SeenOn {
    pub source: String,
    pub source_label: String,
    pub url: Option<String>,
    pub published_at: DateTime<Utc>,
    /// The source withdrew it; the release still counts through another source.
    pub withdrawn: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct ReleaseRow {
    pub id: i64,
    pub media_type: String,
    pub tmdb_id: i64,
    pub season_number: Option<i32>,
    pub variant_key: String,
    pub variant_label: String,
    pub title: String,
    pub poster_path: Option<String>,
    pub name: Option<String>,
    pub group_tag: Option<String>,
    pub published_at: Option<DateTime<Utc>>,
    pub first_seen_at: DateTime<Utc>,
    pub seen_on: Vec<SeenOn>,
}

#[derive(FromRow)]
struct SeenRow {
    release_id: i64,
    name: String,
    label: String,
    url: Option<String>,
    published_at: DateTime<Utc>,
    withdrawn: bool,
}

/// Each release's sightings as "seen on" entries, oldest first.
pub async fn seen_on_map(db: &mut PgConnection, release_ids: &[i64]) -> sqlx::Result<HashMap<i64, Vec<SeenOn>>> {
    let mut seen: HashMap<i64, Vec<SeenOn>> = HashMap::new();
    if release_ids.is_empty() {
        return Ok(seen);
    }
    let rows: Vec<SeenRow> = sqlx::query_as(&format!(
        "SELECT s.release_id, rs.name, rs.label, s.url, s.published_at, \
                s.withdrawn_at IS NOT NULL AS withdrawn \
         FROM sighting s JOIN release_source rs ON rs.id = s.source_id \
         WHERE s.release_id = ANY($1) AND s.match_status NOT IN {HIDDEN_SEEN_ON_STATES} \
         ORDER BY s.published_at, s.id"
    ))
    .bind(release_ids)
    .fetch_all(db)
    .await?;
    for r in rows {
        seen.entry(r.release_id).or_default().push(SeenOn {
            source: r.name,
            source_label: r.label,
            url: r.url,
            published_at: r.published_at,
            withdrawn: r.withdrawn,
        });
    }
    Ok(seen)
}

#[derive(FromRow)]
struct ReleaseDbRow {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
    title_snapshot: String,
    name: Option<String>,
    group_tag: Option<String>,
    published_at: Option<DateTime<Utc>>,
    first_seen_at: DateTime<Utc>,
}

/// The newest `per_title` counting releases of each (media_type, tmdb_id), any
/// season. Search results show these under each title.
pub async fn releases_for_titles(
    db: &mut PgConnection,
    titles: &[(String, i64)],
    per_title: i64,
) -> sqlx::Result<HashMap<(String, i64), Vec<ReleaseRow>>> {
    let mut out: HashMap<(String, i64), Vec<ReleaseRow>> = titles.iter().map(|t| (t.clone(), Vec::new())).collect();
    if titles.is_empty() {
        return Ok(out);
    }
    let (types, ids): (Vec<String>, Vec<i64>) = titles.iter().cloned().unzip();
    let rows: Vec<ReleaseDbRow> = sqlx::query_as(&format!(
        "SELECT r.id, r.media_type, r.tmdb_id, r.season_number, r.variant_key, r.title_snapshot, \
                r.name, r.group_tag, r.published_at, r.first_seen_at \
         FROM release r JOIN ( \
             SELECT x.id, row_number() OVER (PARTITION BY x.media_type, x.tmdb_id \
                 ORDER BY coalesce(x.published_at, x.first_seen_at) DESC, x.id DESC) AS n \
             FROM release x \
             WHERE (x.media_type, x.tmdb_id) IN (SELECT * FROM unnest($1::text[], $2::bigint[])) \
               AND {} \
         ) ranked ON ranked.id = r.id \
         WHERE ranked.n <= $3 ORDER BY ranked.n",
        counts_sql("x")
    ))
    .bind(&types)
    .bind(&ids)
    .bind(per_title)
    .fetch_all(&mut *db)
    .await?;
    let release_ids: Vec<i64> = rows.iter().map(|r| r.id).collect();
    let mut seen = seen_on_map(db, &release_ids).await?;
    let profile = current_profile(db).await?;
    for r in rows {
        let row = ReleaseRow {
            variant_label: profile.label_or_key(&r.variant_key),
            seen_on: seen.remove(&r.id).unwrap_or_default(),
            id: r.id,
            media_type: r.media_type.clone(),
            tmdb_id: r.tmdb_id,
            season_number: r.season_number,
            variant_key: r.variant_key,
            title: r.title_snapshot,
            poster_path: None,
            name: r.name,
            group_tag: r.group_tag,
            published_at: r.published_at,
            first_seen_at: r.first_seen_at,
        };
        out.entry((r.media_type, r.tmdb_id)).or_default().push(row);
    }
    Ok(out)
}
