//! The group's recorded releases (the Python core's `enc0re.releases`).
//!
//! A release is "seen on" a source when one of that source's live sightings
//! points at it and a manager hasn't dismissed that sighting. A release counts
//! (Browse, Suggestions, the claim form, lists, stats) only while it has a live
//! sighting; releases recorded before sightings existed have none and keep
//! counting. `counts_sql` is the one definition.

use std::collections::HashMap;
use crate::time::Ts;

use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::matching::parser::{self, CUT, DR, RES};
use crate::variants::{Profile, current_profile};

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
    /// What this source calls the release.
    pub name: String,
    pub url: Option<String>,
    pub published_at: Ts,
    /// The source withdrew it; the release still counts through another source.
    pub withdrawn: bool,
}

/// A release in columns, worded for people. Display only: matching and claims
/// never read it. None: neither the variant nor the name says.
#[derive(Clone, Debug, Serialize)]
pub struct ReleaseDetails {
    pub resolution: Option<String>,
    /// As the name writes it ("DV HDR10"), else the variant's.
    pub dynamic_range: Option<String>,
    pub source: Option<String>,
    pub video: Option<String>,
    pub audio: Option<String>,
    /// The variant's qualifiers: its cut first, then extras such as IMAX.
    pub cut: Option<String>,
    pub version: Option<String>,
}

impl ReleaseDetails {
    /// `titles`: the catalog's names for the title, which aren't read for details.
    pub fn of(profile: &Profile, variant_key: &str, name: Option<&str>, titles: &[Option<&str>]) -> Self {
        let titles: Vec<String> = titles.iter().flatten().map(|t| (*t).to_owned()).collect();
        let named = name.map(|n| parser::details(n, &titles)).unwrap_or_default();
        let (attributes, mut qualifiers) = profile.describe(variant_key);
        let attribute = |key: &str| attributes.iter().find(|p| p.key == key).map(|p| p.value_label.clone());
        qualifiers.sort_by_key(|p| p.key != CUT);
        let cut: Vec<String> = qualifiers.into_iter().map(|p| p.value_label).collect();
        Self {
            resolution: attribute(RES),
            dynamic_range: named.dynamic_range.or_else(|| attribute(DR)),
            source: named.source,
            video: named.video,
            audio: named.audio,
            cut: (!cut.is_empty()).then(|| cut.join(" · ")),
            version: named.version,
        }
    }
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
    pub published_at: Option<Ts>,
    pub first_seen_at: Ts,
    pub details: ReleaseDetails,
    pub seen_on: Vec<SeenOn>,
}

#[derive(FromRow)]
struct SeenRow {
    release_id: i64,
    source: String,
    label: String,
    name: String,
    url: Option<String>,
    published_at: Ts,
    withdrawn: bool,
}

/// Each release's sightings as "seen on" entries, oldest first.
pub async fn seen_on_map(db: &mut PgConnection, release_ids: &[i64]) -> sqlx::Result<HashMap<i64, Vec<SeenOn>>> {
    let mut seen: HashMap<i64, Vec<SeenOn>> = HashMap::new();
    if release_ids.is_empty() {
        return Ok(seen);
    }
    let rows: Vec<SeenRow> = sqlx::query_as(&format!(
        "SELECT s.release_id, rs.name AS source, rs.label, s.raw_name AS name, s.url, s.published_at, \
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
            source: r.source,
            source_label: r.label,
            name: r.name,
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
    catalog_title: Option<String>,
    original_title: Option<String>,
    name: Option<String>,
    group_tag: Option<String>,
    published_at: Option<Ts>,
    first_seen_at: Ts,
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
                ct.title AS catalog_title, ct.original_title, r.name, r.group_tag, r.published_at, r.first_seen_at \
         FROM release r JOIN ( \
             SELECT x.id, row_number() OVER (PARTITION BY x.media_type, x.tmdb_id \
                 ORDER BY coalesce(x.published_at, x.first_seen_at) DESC, x.id DESC) AS n \
             FROM release x \
             WHERE (x.media_type, x.tmdb_id) IN (SELECT * FROM unnest($1::text[], $2::bigint[])) \
               AND {} \
         ) ranked ON ranked.id = r.id \
         LEFT JOIN catalog_title ct ON ct.media_type = r.media_type AND ct.tmdb_id = r.tmdb_id \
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
        let titles = [r.catalog_title.as_deref(), r.original_title.as_deref()];
        let row = ReleaseRow {
            variant_label: profile.label_or_key(&r.variant_key),
            details: ReleaseDetails::of(&profile, &r.variant_key, r.name.as_deref(), &titles),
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

/// Filters for the members' releases list.
#[derive(Debug, Default)]
pub struct ReleaseFilter {
    /// Title or release name contains.
    pub q: Option<String>,
    pub media_type: Option<String>,
    pub variant_key: Option<String>,
    /// Source name (slug).
    pub seen_on: Option<String>,
    pub not_seen_on: Option<String>,
    /// `key=value` each ("cut=directors"); `key=` means the release has no
    /// value for that qualifier (the plain variant).
    pub qualifiers: Vec<String>,
}

/// LIKE pattern for "contains", with the wildcards escaped (escape `\`).
pub fn like(q: &str) -> String {
    format!("%{}%", q.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_"))
}

const SEEN_ON_SQL: &str = "EXISTS (SELECT 1 FROM sighting s JOIN release_source rs ON rs.id = s.source_id \
     WHERE s.release_id = r.id AND s.match_status NOT IN ('pending', 'dismissed') \
     AND s.withdrawn_at IS NULL AND rs.name = ";

/// (total, one page of releases), newest first.
pub async fn list_releases(
    db: &mut PgConnection,
    f: &ReleaseFilter,
    page: i64,
    page_size: i64,
) -> sqlx::Result<(i64, Vec<ReleaseRow>)> {
    // $1 is always the variant pairs (possibly empty); text values follow.
    let mut where_ = vec![counts_sql("r"), "string_to_array(r.variant_key, '|') @> $1::text[]".to_owned()];
    let mut text: Vec<String> = Vec::new();
    let bind = |text: &mut Vec<String>, value: String| {
        text.push(value);
        format!("${}", text.len() + 1)
    };
    if let Some(q) = f.q.as_deref().map(str::trim).filter(|q| !q.is_empty()) {
        let p = bind(&mut text, like(q));
        where_.push(format!(
            "(coalesce(ct.title, r.title_snapshot) ILIKE {p} ESCAPE '\\' \
             OR ct.original_title ILIKE {p} ESCAPE '\\' OR r.name ILIKE {p} ESCAPE '\\' \
             OR EXISTS (SELECT 1 FROM sighting n WHERE n.release_id = r.id \
                 AND n.match_status NOT IN {HIDDEN_SEEN_ON_STATES} AND n.raw_name ILIKE {p} ESCAPE '\\'))"
        ));
    }
    if let Some(mt) = f.media_type.as_deref().filter(|m| !m.is_empty()) {
        let p = bind(&mut text, mt.to_owned());
        where_.push(format!("r.media_type = {p}"));
    }
    // A base variant also finds its qualified releases ("2160p" finds
    // "2160p · Director's Cut"): every pair of the filter's key is in the release's.
    let mut pairs: Vec<String> = match f.variant_key.as_deref().filter(|v| !v.is_empty()) {
        Some(v) => v.split('|').map(str::to_owned).collect(),
        None => Vec::new(),
    };
    for q in &f.qualifiers {
        let (key, value) = q.split_once('=').unwrap_or((q, ""));
        if value.is_empty() {
            // No pair of the release's key starts with "key=".
            let p = bind(&mut text, format!("|{key}="));
            where_.push(format!("strpos('|' || r.variant_key, {p}) = 0"));
        } else {
            pairs.push(format!("{key}={value}"));
        }
    }
    if let Some(name) = f.seen_on.as_deref().filter(|s| !s.is_empty()) {
        let p = bind(&mut text, name.to_owned());
        where_.push(format!("{SEEN_ON_SQL}{p})"));
    }
    if let Some(name) = f.not_seen_on.as_deref().filter(|s| !s.is_empty()) {
        let p = bind(&mut text, name.to_owned());
        where_.push(format!("NOT {SEEN_ON_SQL}{p})"));
    }
    let condition = where_.join(" AND ");
    let from = "FROM release r LEFT JOIN catalog_title ct ON ct.media_type = r.media_type AND ct.tmdb_id = r.tmdb_id";

    let count_sql = format!("SELECT count(*) {from} WHERE {condition}");
    let mut count = sqlx::query_scalar::<_, i64>(&count_sql).bind(&pairs);
    for t in &text {
        count = count.bind(t);
    }
    let total = count.fetch_one(&mut *db).await?;

    let n = text.len() + 1;
    let page_sql = format!(
        "SELECT r.id, r.media_type, r.tmdb_id, r.season_number, r.variant_key, \
                coalesce(ct.title, r.title_snapshot) AS title_snapshot, ct.original_title, ct.poster_path, \
                r.name, r.group_tag, r.published_at, r.first_seen_at \
         {from} WHERE {condition} \
         ORDER BY coalesce(r.published_at, r.first_seen_at) DESC, r.id DESC \
         OFFSET ${} LIMIT ${}",
        n + 1,
        n + 2
    );
    let mut rows = sqlx::query_as::<_, PageRow>(&page_sql).bind(&pairs);
    for t in &text {
        rows = rows.bind(t);
    }
    let rows = rows.bind((page - 1) * page_size).bind(page_size).fetch_all(&mut *db).await?;

    let ids: Vec<i64> = rows.iter().map(|r| r.id).collect();
    let mut seen = seen_on_map(db, &ids).await?;
    let profile = current_profile(db).await?;
    let items = rows
        .into_iter()
        .map(|r| ReleaseRow {
            variant_label: profile.label_or_key(&r.variant_key),
            details: ReleaseDetails::of(
                &profile,
                &r.variant_key,
                r.name.as_deref(),
                &[Some(&r.title_snapshot), r.original_title.as_deref()],
            ),
            seen_on: seen.remove(&r.id).unwrap_or_default(),
            id: r.id,
            media_type: r.media_type,
            tmdb_id: r.tmdb_id,
            season_number: r.season_number,
            variant_key: r.variant_key,
            title: r.title_snapshot,
            poster_path: r.poster_path,
            name: r.name,
            group_tag: r.group_tag,
            published_at: r.published_at,
            first_seen_at: r.first_seen_at,
        })
        .collect();
    Ok((total, items))
}

#[derive(FromRow)]
struct PageRow {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
    title_snapshot: String,
    original_title: Option<String>,
    poster_path: Option<String>,
    name: Option<String>,
    group_tag: Option<String>,
    published_at: Option<Ts>,
    first_seen_at: Ts,
}
