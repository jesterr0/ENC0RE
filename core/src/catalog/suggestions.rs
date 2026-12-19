//! Rank release-ready movies and seasons missing from the group's catalog
//! (the Python core's `enc0re.catalog.suggestions`).

use chrono::NaiveDate;
use serde_json::Value;
use sqlx::{PgConnection, Row};

use super::browse::requested_out;
use crate::releases::counts_sql;
use crate::sql::{Named, Param};
use crate::tracker_requests::open_sql;

pub const RECENT_DAYS: i32 = 90;
pub const BACKFILL_MIN_VOTES: i32 = 10;

pub struct SuggestionQuery {
    pub media_type: String,
    pub hidden_for: i64,
    pub group_series: bool,
    pub requested_only: bool,
    pub genre_id: Option<i64>,
    pub year_from: Option<i32>,
    pub year_to: Option<i32>,
    pub page: i64,
    pub page_size: i64,
}

pub struct Suggestion {
    pub media_type: String,
    pub tmdb_id: i64,
    pub title: Option<String>,
    pub release_date: Option<NaiveDate>,
    pub popularity: Option<f64>,
    pub poster_path: Option<String>,
    pub season_number: Option<i32>,
    pub season_name: Option<String>,
    pub episode_count: Option<i32>,
    pub air_date: Option<NaiveDate>,
    pub listed: Option<bool>,
    pub request: Option<Value>,
    pub requested_variant: Option<String>,
    pub available_on: Option<NaiveDate>,
    /// digital, physical or season.
    pub evidence: Option<String>,
    /// requested, recent or missing.
    pub reason: Option<String>,
}

pub struct Ranked {
    pub total: i64,
    pub readiness_available: bool,
    pub items: Vec<Suggestion>,
}

pub async fn ranked_suggestions(db: &mut PgConnection, q: &SuggestionQuery, variant_keys: Vec<String>) -> sqlx::Result<Ranked> {
    let tv = q.media_type == "tv";
    let season = if tv { "s.season_number" } else { "-1" };
    let (source, readiness, available_on, recent, availability_table, evidence, shown_date, details, page_details);
    if tv {
        source = "JOIN catalog_season_availability a ON a.series_id = t.tmdb_id \
                  JOIN catalog_season s USING (series_id, season_number)"
            .to_owned();
        readiness = "a.ready_on < CURRENT_DATE".to_owned();
        available_on = "a.ready_on";
        recent = "a.finale_known AND a.ready_on >= CURRENT_DATE - :recent_days".to_owned();
        availability_table = "catalog_season_availability";
        evidence = "'season'";
        shown_date = "s.air_date";
        details = "s.season_number, s.name AS season_name, s.episode_count, s.air_date, true AS listed";
        page_details = "JOIN catalog_season s ON s.series_id = t.tmdb_id AND s.season_number = r.unit_season".to_owned();
    } else {
        source = "JOIN catalog_movie_availability a ON a.tmdb_id = t.tmdb_id".to_owned();
        available_on = "least(a.digital_on, a.physical_on)";
        readiness = format!("{available_on} <= CURRENT_DATE");
        recent = format!("{available_on} >= CURRENT_DATE - :recent_days");
        availability_table = "catalog_movie_availability";
        evidence = "CASE WHEN a.digital_on = r.available_on THEN 'digital' ELSE 'physical' END";
        shown_date = "t.release_date";
        details = "NULL::int AS season_number, NULL::text AS season_name, NULL::int AS episode_count, \
                   NULL::date AS air_date, NULL::boolean AS listed";
        page_details = source.clone();
    }

    let unit = |alias: &str| {
        format!("{alias}.media_type = :mt AND {alias}.tmdb_id = t.tmdb_id AND coalesce({alias}.season_number, -1) = {season}")
    };
    let mut wh = vec![
        "t.media_type = :mt".to_owned(),
        readiness,
        format!("NOT EXISTS (SELECT 1 FROM release rel WHERE {} AND {})", unit("rel"), counts_sql("rel")),
        format!("NOT EXISTS (SELECT 1 FROM claim c WHERE {} AND c.state = 'active')", unit("c")),
        format!("NOT EXISTS (SELECT 1 FROM hidden_suggestion h WHERE {} AND h.user_id = :user)", unit("h")),
        format!(
            "NOT EXISTS (SELECT 1 FROM title_block b WHERE b.media_type = :mt \
             AND b.tmdb_id = t.tmdb_id AND (b.season_number IS NULL OR b.season_number = {season}))"
        ),
    ];
    if !tv {
        wh.push(
            "NOT EXISTS (SELECT 1 FROM suggestion_removal_request m WHERE m.tmdb_id = t.tmdb_id \
             AND m.decision = 'approved' AND m.restored_at IS NULL)"
                .to_owned(),
        );
    }
    if q.requested_only {
        wh.push("k.tmdb_id IS NOT NULL".to_owned());
    } else {
        let runtime = if tv { "" } else { " AND t.runtime > 0" };
        wh.push(format!(
            "(k.tmdb_id IS NOT NULL OR (t.poster_path IS NOT NULL AND t.title IS NOT NULL{runtime} \
             AND ({recent} OR t.vote_count >= :min_votes)))"
        ));
    }
    if q.genre_id.is_some() {
        wh.push(
            "EXISTS (SELECT 1 FROM catalog_title_genre g WHERE g.media_type = :mt \
             AND g.genre_id = :genre AND g.tmdb_id = t.tmdb_id)"
                .to_owned(),
        );
    }
    if q.year_from.is_some() {
        wh.push(format!("{shown_date} >= make_date(:year_from, 1, 1)"));
    }
    if q.year_to.is_some() {
        wh.push(format!("{shown_date} < make_date(:year_to + 1, 1, 1)"));
    }

    // Rank each series by its best matching season. Use identical ordering for
    // page selection and rendering so the seasons of a series stay together.
    let rank = "priority, recent_on DESC NULLS LAST, popularity DESC NULLS LAST, tmdb_id, unit_season";
    let grouped = tv && q.group_series;
    let entries = if grouped {
        format!("SELECT DISTINCT ON (tmdb_id) * FROM ranked ORDER BY tmdb_id, {rank}")
    } else {
        "SELECT * FROM ranked".to_owned()
    };
    let mut page_match = "p.tmdb_id = r.tmdb_id".to_owned();
    if !grouped {
        page_match.push_str(" AND p.unit_season = r.unit_season");
    }
    let page_order = rank.split(", ").map(|key| format!("p.{key}")).collect::<Vec<_>>().join(", ");
    let open = open_sql("k");
    let where_sql = wh.join(" AND ");

    let sql = format!(
        "WITH requests AS (
            SELECT DISTINCT ON (k.tmdb_id, coalesce(k.season_number, -1))
                   k.tmdb_id, coalesce(k.season_number, -1) AS unit_season, k.variant_key,
                   jsonb_build_object(
                       'count', count(*) OVER (PARTITION BY k.tmdb_id, k.season_number),
                       'source', rs.label, 'reward_amount', k.reward_amount,
                       'reward_unit', k.reward_unit
                   ) AS request
            FROM tracker_request k JOIN release_source rs ON rs.id = k.source_id
            WHERE k.media_type = :mt AND k.tmdb_id IS NOT NULL AND {open}
              AND k.match_status = 'matched'
              AND (k.variant_key IS NULL OR k.variant_key = ANY(:variants))
            ORDER BY k.tmdb_id, coalesce(k.season_number, -1),
                     k.requested_at, k.id
        ), ranked AS MATERIALIZED (
            SELECT t.tmdb_id, {season} AS unit_season, t.popularity,
                   {available_on} AS available_on,
                   CASE WHEN {recent} THEN {available_on} END AS recent_on,
                   CASE WHEN k.tmdb_id IS NOT NULL THEN 0
                        WHEN {recent} THEN 1
                        ELSE 2 END AS priority
            FROM catalog_title t {source}
            LEFT JOIN requests k ON k.tmdb_id = t.tmdb_id AND k.unit_season = {season}
            WHERE {where_sql}
        ), entries AS MATERIALIZED ({entries}),
        page_entries AS (
            SELECT * FROM entries ORDER BY {rank} LIMIT :limit OFFSET :offset
        ), page_items AS (
            SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity,
                   t.poster_path, {details}, k.request, k.variant_key AS requested_variant,
                   r.available_on, {evidence} AS evidence, 'open' AS state, NULL AS claimed_by,
                   CASE r.priority WHEN 0 THEN 'requested'
                                   WHEN 1 THEN 'recent' ELSE 'missing' END AS reason,
                   row_number() OVER (ORDER BY {page_order}, r.priority,
                                      r.recent_on DESC NULLS LAST, r.unit_season) AS position
            FROM page_entries p JOIN ranked r ON {page_match}
            JOIN catalog_title t ON t.media_type = :mt AND t.tmdb_id = r.tmdb_id
            {page_details}
            LEFT JOIN requests k ON k.tmdb_id = r.tmdb_id AND k.unit_season = r.unit_season
        )
        SELECT totals.total, EXISTS (SELECT 1 FROM {availability_table}) AS readiness_available,
               items.* FROM (SELECT count(*) AS total FROM entries) totals
        LEFT JOIN page_items items ON true ORDER BY items.position"
    );
    let mut params = vec![
        ("mt", Param::Text(q.media_type.clone())),
        ("user", Param::I64(q.hidden_for)),
        ("variants", Param::TextArray(variant_keys)),
        ("recent_days", Param::I32(RECENT_DAYS)),
        ("min_votes", Param::I32(BACKFILL_MIN_VOTES)),
        ("limit", Param::I64(q.page_size)),
        ("offset", Param::I64((q.page - 1) * q.page_size)),
    ];
    if let Some(genre) = q.genre_id {
        params.push(("genre", Param::I64(genre)));
    }
    if let Some(year) = q.year_from {
        params.push(("year_from", Param::I32(year)));
    }
    if let Some(year) = q.year_to {
        params.push(("year_to", Param::I32(year)));
    }
    let named = Named::new(&sql, &params);
    let rows = named.query().fetch_all(&mut *db).await?;
    let total: i64 = rows.first().map_or(0, |r| r.get("total"));
    let readiness_available: bool = rows.first().is_some_and(|r| r.get("readiness_available"));
    let items = rows
        .iter()
        .filter(|r| r.get::<Option<i64>, _>("tmdb_id").is_some())
        .map(|r| Suggestion {
            media_type: r.get("media_type"),
            tmdb_id: r.get("tmdb_id"),
            title: r.get("title"),
            release_date: r.get("release_date"),
            popularity: r.get("popularity"),
            poster_path: r.get("poster_path"),
            season_number: r.get("season_number"),
            season_name: r.get("season_name"),
            episode_count: r.get("episode_count"),
            air_date: r.get("air_date"),
            listed: r.get("listed"),
            request: requested_out(r.get("request")),
            requested_variant: r.get("requested_variant"),
            available_on: r.get("available_on"),
            evidence: r.get("evidence"),
            reason: r.get("reason"),
        })
        .collect();
    Ok(Ranked { total, readiness_available, items })
}
