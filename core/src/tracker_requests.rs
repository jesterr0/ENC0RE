//! Tracker requests, as members and managers see them (the Python core's
//! `enc0re.tracker_requests`, docs/scope/request-sources.md).
//!
//! One definition of "open": the tracker says `open`, nothing withdrew or
//! dismissed it, and Enc0re found no release for it.

use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::sql::{Named, Param};
use crate::time::Ts;
use crate::variants::Profile;

/// `open_sql(alias)`: an open request on the table aliased `alias`.
pub fn open_sql(alias: &str) -> String {
    format!(
        "{alias}.status = 'open' AND {alias}.match_status <> 'dismissed' \
         AND {alias}.withdrawn_at IS NULL AND {alias}.fulfilled_release_id IS NULL"
    )
}

/// Requests members see: not withdrawn, not dismissed.
fn listed_sql(alias: &str) -> String {
    format!("{alias}.withdrawn_at IS NULL AND {alias}.match_status <> 'dismissed'")
}

/// Why matching decided as it did (the Python core's `matching.match.REASONS`
/// and `matching.requests.REASONS_MATCHED`).
pub fn reason_text(reason: &str) -> Option<&'static str> {
    Some(match reason {
        "completed" => "Completed the active claim.",
        "no_active_claim" => "Recorded the release; nobody had claimed it.",
        "predates_claim" => "Recorded the release; it was published before the claim.",
        "claim_closed" => "Recorded the release; the claim was closed before it could complete.",
        "observed_only" => "Recorded the release; the source only observes, so the claim stays open.",
        "group_tags_unset" => "The group's release tags are not set (Settings → Releases → Release matching).",
        "no_group" => "The release name has no group tag.",
        "no_external_ids" => "The source sent no TMDb or IMDb ID.",
        "unknown_title" => "The IMDb ID is not in the catalog.",
        "conflicting_ids" => "The TMDb and IMDb IDs point at different titles.",
        "unknown_scope" => "Can't tell whether this is a season pack or an episode.",
        "scope_conflict" => "The scope doesn't fit the title's media type.",
        "multi_season" => "The release covers several seasons.",
        "missing_evidence" => "The release doesn't say which variant it is.",
        "ambiguous_variant" => "Several claimable variants fit this release.",
        "stale_resolution" => "A manager resolved this release to a value the variant profile no longer has.",
        "release_conflict" => "A release with this name was already matched to other work.",
        "tolerance_window" => "Published too close to the claim's creation to be sure.",
        "untrusted_source" => "Seen on a source in review mode. Confirm it to record the release.",
        "error" => "Matching failed repeatedly; see the error.",
        "not_our_group" => "Released by another group.",
        "episode" => "A single episode never completes a season.",
        "scope_disabled" => "The group doesn't claim this scope.",
        "variant_not_claimable" => "Not a claimable variant.",
        "withdrawn" => "The source withdrew this item before it was matched.",
        "variant" => "Asks for one variant.",
        "whole_unit" => "The name doesn't pick one variant; asks for the whole title or season.",
        _ => return None,
    })
}

/// A request as the Requests page, the title page and managers see it.
#[derive(Clone, Debug, Serialize)]
pub struct RequestRow {
    pub id: i64,
    pub source: String,
    pub source_label: String,
    pub source_item_id: String,
    pub name: String,
    pub url: Option<String>,
    pub requested_at: Ts,
    /// What members see: the tracker's status, or `filled` once Enc0re found a release.
    pub state: &'static str,
    pub fulfilled: bool,
    pub claimed_on_tracker: Option<bool>,
    /// A decimal, as a string (pydantic's `Decimal`).
    pub reward_amount: Option<String>,
    pub reward_unit: Option<String>,
    pub match_status: String,
    pub match_reason: Option<String>,
    pub message: Option<String>,
    pub media_type: Option<String>,
    pub tmdb_id: Option<i64>,
    pub title: Option<String>,
    pub season_number: Option<i32>,
    pub episode_number: Option<i32>,
    pub variant_key: Option<String>,
    pub variant_label: Option<String>,
    pub claimed_by: Option<String>,
}

#[derive(FromRow)]
struct RequestDb {
    id: i64,
    source: String,
    source_label: String,
    source_item_id: String,
    name: String,
    url: Option<String>,
    requested_at: Ts,
    status: String,
    fulfilled: bool,
    claimed_on_tracker: Option<bool>,
    reward_amount: Option<String>,
    reward_unit: Option<String>,
    match_status: String,
    match_reason: Option<String>,
    match_detail: Option<String>,
    media_type: Option<String>,
    tmdb_id: Option<i64>,
    title: Option<String>,
    season_number: Option<i32>,
    episode_number: Option<i32>,
    variant_key: Option<String>,
    claimed_by: Option<String>,
}

#[derive(Clone, Debug, Default)]
pub struct RequestFilter {
    /// open, pending or filled.
    pub state: Option<String>,
    /// Source name (slug).
    pub source: Option<String>,
    pub media_type: Option<String>,
    /// One title, for the title page.
    pub title: Option<(String, i64)>,
    /// Managers' queue.
    pub unresolved: bool,
    /// One request by id, whatever its state.
    pub id: Option<i64>,
}

fn conditions(f: &RequestFilter, params: &mut Vec<(&'static str, Param)>) -> Vec<String> {
    let mut conds = match f.id {
        Some(id) => {
            params.push(("id", Param::I64(id)));
            vec!["q.id = :id".to_owned()]
        }
        None => vec![listed_sql("q")],
    };
    if f.unresolved {
        conds.push("q.match_status = 'unresolved'".into());
    }
    if let Some(source) = &f.source {
        conds.push("rs.name = :source".into());
        params.push(("source", Param::Text(source.clone())));
    }
    if let Some(mt) = &f.media_type {
        conds.push("q.media_type = :mt".into());
        params.push(("mt", Param::Text(mt.clone())));
    }
    if let Some((mt, id)) = &f.title {
        conds.push("q.media_type = :title_mt AND q.tmdb_id = :title_id AND q.match_status = 'matched'".into());
        params.push(("title_mt", Param::Text(mt.clone())));
        params.push(("title_id", Param::I64(*id)));
    }
    match f.state.as_deref() {
        Some("open") => conds.push(open_sql("q")),
        Some("pending") => conds.push("q.status = 'pending'".into()),
        Some("filled") => conds.push(
            "(q.status = 'filled' OR (q.status = 'open' AND q.fulfilled_release_id IS NOT NULL))".into(),
        ),
        _ => {}
    }
    conds
}

/// (total, one page): open first, then pending, then filled; open ones by
/// reward (highest first, none last), then oldest.
pub async fn list_requests(
    db: &mut PgConnection,
    f: &RequestFilter,
    page: i64,
    page_size: i64,
    profile: &Profile,
) -> sqlx::Result<(i64, Vec<RequestRow>)> {
    let mut params = Vec::new();
    let wh = conditions(f, &mut params).join(" AND ");
    let count = Named::new(
        &format!("SELECT count(*) FROM tracker_request q JOIN release_source rs ON rs.id = q.source_id WHERE {wh}"),
        &params,
    );
    let total: i64 = sqlx::query_scalar_with(&count.sql, count.arguments()).fetch_one(&mut *db).await?;
    params.push(("limit", Param::I64(page_size)));
    params.push(("offset", Param::I64((page - 1) * page_size)));
    let rows = Named::new(
        &format!(
            "SELECT q.id, rs.name AS source, rs.label AS source_label, q.source_item_id, q.name, q.url, \
                    q.requested_at, q.status, q.fulfilled_release_id IS NOT NULL AS fulfilled, \
                    q.claimed_on_tracker, q.reward_amount::text AS reward_amount, q.reward_unit, \
                    q.match_status, q.match_reason, q.match_detail, q.media_type, q.tmdb_id, t.title, \
                    q.season_number, q.episode_number, q.variant_key, \
                    (SELECT a.username FROM app_user a JOIN claim c ON c.member_id = a.id \
                      WHERE c.state = 'active' AND c.media_type = q.media_type AND c.tmdb_id = q.tmdb_id \
                        AND c.season_number IS NOT DISTINCT FROM q.season_number \
                        AND (q.variant_key IS NULL OR c.variant_key = q.variant_key) \
                      ORDER BY c.created_at LIMIT 1) AS claimed_by \
             FROM tracker_request q JOIN release_source rs ON rs.id = q.source_id \
             LEFT JOIN catalog_title t ON t.media_type = q.media_type AND t.tmdb_id = q.tmdb_id \
             WHERE {wh} \
             ORDER BY CASE WHEN {} THEN 0 WHEN q.status = 'pending' THEN 1 ELSE 2 END, \
                      q.reward_amount DESC NULLS LAST, q.requested_at, q.id \
             LIMIT :limit OFFSET :offset",
            open_sql("q")
        ),
        &params,
    );
    let found: Vec<RequestDb> = sqlx::query_as_with(&rows.sql, rows.arguments()).fetch_all(&mut *db).await?;
    let out = found
        .into_iter()
        .map(|q| {
            let state = match q.status.as_str() {
                "filled" => "filled",
                "pending" => "pending",
                _ if q.fulfilled => "filled",
                _ => "open",
            };
            let message = q.match_reason.as_deref().and_then(reason_text).map(|text| match &q.match_detail {
                Some(detail) if !detail.is_empty() => format!("{text} {detail}"),
                _ => text.to_owned(),
            });
            RequestRow {
                id: q.id,
                source: q.source,
                source_label: q.source_label,
                source_item_id: q.source_item_id,
                name: q.name,
                url: q.url,
                requested_at: q.requested_at,
                state,
                fulfilled: q.fulfilled,
                claimed_on_tracker: q.claimed_on_tracker,
                reward_amount: q.reward_amount,
                reward_unit: q.reward_unit,
                variant_label: q.variant_key.as_deref().map(|k| profile.label_or_key(k)),
                claimed_by: if q.match_status == "matched" { q.claimed_by } else { None },
                match_status: q.match_status,
                match_reason: q.match_reason,
                message,
                media_type: q.media_type,
                tmdb_id: q.tmdb_id,
                title: q.title,
                season_number: q.season_number,
                episode_number: q.episode_number,
                variant_key: q.variant_key,
            }
        })
        .collect();
    Ok((total, out))
}

/// (name, label) of the sources that have listed requests, for the filter.
pub async fn request_sources(db: &mut PgConnection) -> sqlx::Result<Vec<(String, String)>> {
    sqlx::query_as(&format!(
        "SELECT rs.name, rs.label FROM release_source rs \
         WHERE EXISTS (SELECT 1 FROM tracker_request q WHERE q.source_id = rs.id AND {}) ORDER BY rs.label",
        listed_sql("q")
    ))
    .fetch_all(db)
    .await
}

/// An open request a claim of some work would answer.
#[derive(Clone, Debug, Serialize, FromRow)]
pub struct OpenRequest {
    #[serde(rename = "source")]
    pub source_label: String,
    pub url: Option<String>,
    pub reward_amount: Option<f64>,
    pub reward_unit: Option<String>,
}

/// Open requests a claim of this work (and variant) would answer: the claim
/// form's "Requested on …". Highest reward first.
pub async fn open_for_work(
    db: &mut PgConnection,
    media_type: &str,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: &str,
) -> sqlx::Result<Vec<OpenRequest>> {
    sqlx::query_as(&format!(
        "SELECT rs.label AS source_label, q.url, q.reward_amount::float8 AS reward_amount, q.reward_unit \
         FROM tracker_request q JOIN release_source rs ON rs.id = q.source_id \
         WHERE {} AND q.media_type = $1 AND q.tmdb_id = $2 \
           AND q.season_number IS NOT DISTINCT FROM $3 \
           AND (q.variant_key IS NULL OR q.variant_key = $4) \
         ORDER BY q.reward_amount DESC NULLS LAST, q.requested_at, q.id",
        open_sql("q")
    ))
    .bind(media_type)
    .bind(tmdb_id)
    .bind(season_number)
    .bind(variant_key)
    .fetch_all(db)
    .await
}

/// The managers' queue of requests to review: how many, and the oldest
/// arrival.
pub async fn request_review_summary(db: &mut PgConnection) -> sqlx::Result<(i64, Option<Ts>)> {
    sqlx::query_as(&format!(
        "SELECT count(*), min(q.ingested_at) FROM tracker_request q WHERE {} AND q.match_status = 'unresolved'",
        listed_sql("q")
    ))
    .fetch_one(db)
    .await
}
