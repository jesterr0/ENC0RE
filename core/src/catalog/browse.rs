//! Browse: the catalog joined with local claim and release state (the Python
//! core's `enc0re.catalog.browse`; its docstring explains the query's shape).
//!
//! Units of work: a movie is one row per title; a series is one row per season
//! (number > 0, specials optional). A unit "needs" a variant when it has no
//! release and no active claim for that variant, and no manager block. Results
//! are ordered by popularity (descending, NULLs last), tmdb_id, season_number.
//! Browse doesn't count: a page fetches one entry past `page_size` to learn
//! whether another follows, and only the last page knows the total.

use chrono::NaiveDate;
use serde::Serialize;
use serde_json::Value;
use sqlx::{PgConnection, Row};

use crate::releases::counts_sql;
use crate::sql::{Named, Param};
use crate::web::routes::me::OPEN_REQUEST_SQL;

pub const MAX_PAGE_SIZE: i64 = 100;

/// Season numbers that have a claim (any state) or a release but that TMDB
/// doesn't list (decision 0002). Start a statement with it, then read
/// `unlisted_season`, whose columns match catalog_season's.
pub fn unlisted_seasons_cte() -> String {
    format!(
        "WITH unlisted_season AS MATERIALIZED (
    SELECT u.tmdb_id AS series_id, u.season_number, NULL::text AS name,
           NULL::int AS episode_count, NULL::date AS air_date
    FROM (
        SELECT tmdb_id, season_number FROM claim
        WHERE media_type = 'tv' AND season_number IS NOT NULL
        UNION
        SELECT tmdb_id, season_number FROM release r
        WHERE media_type = 'tv' AND season_number IS NOT NULL AND {}
    ) u
    WHERE NOT EXISTS (SELECT 1 FROM catalog_season x
                      WHERE x.series_id = u.tmdb_id AND x.season_number = u.season_number)
)
",
        counts_sql("r")
    )
}

/// `open_sql(alias)`: an open tracker request, on the table aliased `alias`.
pub fn open_request_sql(alias: &str) -> String {
    OPEN_REQUEST_SQL
        .split(" AND ")
        .map(|part| format!("{alias}.{}", part.trim()))
        .collect::<Vec<_>>()
        .join(" AND ")
}

/// One season of a series: TMDB's, or an unlisted one with a claim or a release.
#[derive(Clone, Debug, Serialize, sqlx::FromRow)]
pub struct SeasonRow {
    pub season_number: i32,
    pub name: Option<String>,
    pub episode_count: Option<i32>,
    pub air_date: Option<NaiveDate>,
    /// False for a season TMDB doesn't list that has a claim or a release.
    pub listed: bool,
}

/// One series' seasons: TMDB's plus unlisted ones with a claim or a release.
pub async fn series_seasons(db: &mut PgConnection, tmdb_id: i64) -> sqlx::Result<Vec<SeasonRow>> {
    sqlx::query_as(&format!(
        "SELECT season_number, name, episode_count, air_date, true AS listed
        FROM catalog_season WHERE series_id = $1
        UNION ALL
        SELECT u.season_number, NULL, NULL, NULL, false FROM (
            SELECT season_number FROM claim
            WHERE media_type = 'tv' AND tmdb_id = $1 AND season_number IS NOT NULL
            UNION
            SELECT season_number FROM release r
            WHERE media_type = 'tv' AND tmdb_id = $1 AND season_number IS NOT NULL AND {}
        ) u
        WHERE NOT EXISTS (SELECT 1 FROM catalog_season x
                          WHERE x.series_id = $1 AND x.season_number = u.season_number)
        ORDER BY 1",
        counts_sql("r")
    ))
    .bind(tmdb_id)
    .fetch_all(db)
    .await
}

#[derive(Clone, Debug)]
pub struct BrowseQuery {
    pub media_type: String,
    pub variant_key: String,
    /// "needs" or "all".
    pub availability: String,
    pub genre_id: Option<i64>,
    pub year_from: Option<i32>,
    pub year_to: Option<i32>,
    pub include_specials: bool,
    /// Keep only units with a release of this variant.
    pub has_variant: Option<String>,
    /// Drop units this member hid from Suggestions for variant_key.
    pub hidden_for: Option<i64>,
    pub exclude_removed: bool,
    /// Keep only units with an open tracker request for this variant (or any).
    pub requested_only: bool,
    /// TV: page by series.
    pub group_series: bool,
    pub page: i64,
    pub page_size: i64,
}

impl BrowseQuery {
    pub fn new(media_type: &str, variant_key: &str) -> Self {
        Self {
            media_type: media_type.into(),
            variant_key: variant_key.into(),
            availability: "needs".into(),
            genre_id: None,
            year_from: None,
            year_to: None,
            include_specials: false,
            has_variant: None,
            hidden_for: None,
            exclude_removed: false,
            requested_only: false,
            group_series: false,
            page: 1,
            page_size: 50,
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct BrowseItem {
    pub media_type: String,
    pub tmdb_id: i64,
    pub title: Option<String>,
    pub release_date: Option<NaiveDate>,
    pub popularity: Option<f64>,
    pub poster_path: Option<String>,
    pub season_number: Option<i32>,
    pub season_name: Option<String>,
    pub episode_count: Option<i32>,
    /// The season's own first air date (TV only); release_date is the series'.
    pub air_date: Option<NaiveDate>,
    /// False for a season TMDB doesn't list; None for movies.
    pub listed: Option<bool>,
    /// open, claimed or released.
    pub state: &'static str,
    pub claimed_by: Option<String>,
    pub blocked_reason: Option<String>,
    /// The best open tracker request for this unit and variant.
    pub request: Option<Value>,
}

#[derive(Clone, Debug, Serialize)]
pub struct BrowsePage {
    /// Known only on the last page.
    pub total: Option<i64>,
    pub page: i64,
    pub page_size: i64,
    pub has_more: bool,
    pub items: Vec<BrowseItem>,
}

/// A request object as pydantic's `RequestedOut` gives it: the reward is a
/// float (`10.0`), whatever JSON number the database built.
pub fn requested_out(request: Option<Value>) -> Option<Value> {
    let mut request = request?;
    if let Some(amount) = request.get_mut("reward_amount").filter(|a| a.is_number()) {
        *amount = Value::from(amount.as_f64().unwrap_or(0.0));
    }
    Some(request)
}

fn work_match(alias: &str, row: &str, season_expr: &str, variant: Option<&str>) -> String {
    let mut s = format!(
        "{alias}.media_type = {row}.media_type AND {alias}.tmdb_id = {row}.tmdb_id \
         AND coalesce({alias}.season_number, -1) = {season_expr}"
    );
    if let Some(variant) = variant {
        s.push_str(&format!(" AND {alias}.variant_key = {variant}"));
    }
    s
}

/// A block on the whole title, or on this season.
fn block_match(alias: &str, row: &str, season_expr: &str) -> String {
    format!(
        "{alias}.media_type = {row}.media_type AND {alias}.tmdb_id = {row}.tmdb_id \
         AND ({alias}.season_number IS NULL OR {alias}.season_number = {season_expr})"
    )
}

/// An open request for this unit that this variant would answer.
fn request_match(alias: &str, row: &str, season_expr: &str) -> String {
    format!(
        "{} AND {alias}.media_type = {row}.media_type AND {alias}.tmdb_id = {row}.tmdb_id \
         AND coalesce({alias}.season_number, -1) = {season_expr} \
         AND ({alias}.variant_key IS NULL OR {alias}.variant_key = :variant)",
        open_request_sql(alias)
    )
}

fn build(q: &BrowseQuery) -> Named {
    let tv = q.media_type == "tv";
    let mut params: Vec<(&str, Param)> =
        vec![("mt", Param::Text(q.media_type.clone())), ("variant", Param::Text(q.variant_key.clone()))];
    let mut wh: Vec<String> = vec!["t.media_type = :mt".into()];
    let (year_expr, sources): (&str, Vec<(Option<&str>, &str)>) = if tv {
        wh.push(if q.include_specials { "s.season_number >= 0" } else { "s.season_number > 0" }.into());
        // A season's year is its own air date; fall back to the series' first air date.
        ("coalesce(s.air_date, t.release_date)", vec![(Some("catalog_season"), "true"), (Some("unlisted_season"), "false")])
    } else {
        ("t.release_date", vec![(None, "NULL::boolean")])
    };
    if let Some(genre) = q.genre_id {
        wh.push(
            "EXISTS (SELECT 1 FROM catalog_title_genre g WHERE g.media_type = :mt \
             AND g.genre_id = :genre AND g.tmdb_id = t.tmdb_id)"
                .into(),
        );
        params.push(("genre", Param::I64(genre)));
    }
    if let Some(year) = q.year_from {
        wh.push(format!("{year_expr} >= make_date(:year_from, 1, 1)"));
        params.push(("year_from", Param::I32(year)));
    }
    if let Some(year) = q.year_to {
        wh.push(format!("{year_expr} < make_date(:year_to + 1, 1, 1)"));
        params.push(("year_to", Param::I32(year)));
    }
    let season_expr = if tv { "s.season_number" } else { "-1" };
    if let Some(has) = &q.has_variant {
        wh.push(format!(
            "EXISTS (SELECT 1 FROM release h WHERE {} AND {})",
            work_match("h", "t", season_expr, Some(":has_variant")),
            counts_sql("h")
        ));
        params.push(("has_variant", Param::Text(has.clone())));
    }
    if let Some(user) = q.hidden_for {
        wh.push(format!(
            "NOT EXISTS (SELECT 1 FROM hidden_suggestion x WHERE x.user_id = :hidden_for AND {} \
             AND x.variant_key IN ('', :variant))",
            work_match("x", "t", season_expr, None)
        ));
        params.push(("hidden_for", Param::I64(user)));
    }
    if q.exclude_removed && !tv {
        wh.push(
            "NOT EXISTS (SELECT 1 FROM suggestion_removal_request m WHERE m.tmdb_id = t.tmdb_id \
             AND m.decision = 'approved' AND m.restored_at IS NULL)"
                .into(),
        );
    }
    if q.requested_only {
        wh.push(format!("EXISTS (SELECT 1 FROM tracker_request k WHERE {})", request_match("k", "t", season_expr)));
    }
    if q.availability == "needs" {
        wh.push(format!(
            "NOT EXISTS (SELECT 1 FROM claim c WHERE c.state = 'active' AND {})",
            work_match("c", "t", season_expr, Some(":variant"))
        ));
        wh.push(format!(
            "NOT EXISTS (SELECT 1 FROM release r WHERE {} AND {})",
            work_match("r", "t", season_expr, Some(":variant")),
            counts_sql("r")
        ));
        wh.push(format!("NOT EXISTS (SELECT 1 FROM title_block b WHERE {})", block_match("b", "t", season_expr)));
    }
    let where_sql = wh.join(" AND ");
    params.push(("limit", Param::I64(q.page_size + 1)));
    params.push(("offset", Param::I64((q.page - 1) * q.page_size)));

    let frm = |source: Option<&str>| match source {
        None => "catalog_title t".to_owned(),
        Some(s) => format!("catalog_title t JOIN {s} s ON s.series_id = t.tmdb_id"),
    };
    let rows = |source: Option<&str>, listed: &str, extra: &str| {
        let season_cols = if source.is_some() {
            "s.season_number, s.name AS season_name, s.episode_count, s.air_date"
        } else {
            "NULL::int AS season_number, NULL::text AS season_name, NULL::int AS episode_count, NULL::date AS air_date"
        };
        format!(
            "SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity, \
             t.poster_path, {season_cols}, {listed} AS listed FROM {} WHERE {where_sql}{extra}",
            frm(source)
        )
    };

    let order = "popularity DESC NULLS LAST, tmdb_id, season_number";
    let u_season = "coalesce(u.season_number, -1)";
    let outer = format!(
        "SELECT u.*,
               EXISTS (SELECT 1 FROM release r WHERE {} AND {}) AS released,
               (SELECT a.username FROM claim c JOIN app_user a ON a.id = c.member_id
                 WHERE c.state = 'active' AND {}) AS claimed_by,
               (SELECT b.reason FROM title_block b WHERE {}
                 ORDER BY b.season_number NULLS FIRST LIMIT 1) AS blocked_reason,
               (SELECT jsonb_build_object('count', count(*) OVER (), 'source', rs.label,
                                          'reward_amount', k.reward_amount,
                                          'reward_unit', k.reward_unit)
                  FROM tracker_request k JOIN release_source rs ON rs.id = k.source_id
                 WHERE {}
                 ORDER BY k.reward_amount DESC NULLS LAST, k.requested_at LIMIT 1) AS request",
        work_match("r", "u", u_season, Some(":variant")),
        counts_sql("r"),
        work_match("c", "u", u_season, Some(":variant")),
        block_match("b", "u", u_season),
        request_match("k", "u", u_season),
    );
    let cte = if tv { unlisted_seasons_cte() } else { String::new() };

    let sql = if tv && q.group_series {
        let matches: Vec<String> = sources
            .iter()
            .map(|(src, _)| {
                format!("EXISTS (SELECT 1 FROM {} s WHERE s.series_id = t.tmdb_id AND {where_sql})", src.unwrap_or_default())
            })
            .collect();
        let series_page = format!(
            "SELECT t.tmdb_id FROM catalog_title t WHERE t.media_type = :mt AND ({}) \
             ORDER BY t.popularity DESC NULLS LAST, t.tmdb_id LIMIT :limit OFFSET :offset",
            matches.join(" OR ")
        );
        let in_page = " AND t.tmdb_id IN (SELECT tmdb_id FROM page_series)";
        let union: Vec<String> = sources.iter().map(|(src, listed)| rows(*src, listed, in_page)).collect();
        format!(
            "{cte}, page_series AS MATERIALIZED ({series_page}) {outer} FROM ({}) u ORDER BY {order}",
            union.join(" UNION ALL ")
        )
    } else {
        // Each branch can stop after offset + limit rows; the outer query merges them.
        let branch = format!(" ORDER BY {order} LIMIT :limit + :offset");
        let union: Vec<String> = sources.iter().map(|(src, listed)| format!("({}{branch})", rows(*src, listed, ""))).collect();
        format!("{cte} {outer} FROM ({}) u ORDER BY {order} LIMIT :limit OFFSET :offset", union.join(" UNION ALL "))
    };
    Named::new(&sql, &params)
}

pub async fn browse(db: &mut PgConnection, q: &BrowseQuery) -> sqlx::Result<BrowsePage> {
    let named = build(q);
    let rows = named.query().fetch_all(db).await?;
    let mut items: Vec<BrowseItem> = rows
        .iter()
        .map(|r| {
            let released: bool = r.get("released");
            let claimed_by: Option<String> = r.get("claimed_by");
            BrowseItem {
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
                state: if released {
                    "released"
                } else if claimed_by.is_some() {
                    "claimed"
                } else {
                    "open"
                },
                claimed_by,
                blocked_reason: r.get("blocked_reason"),
                request: requested_out(r.get("request")),
            }
        })
        .collect();
    // Entries are rows, or series with group_series (a series' rows are adjacent).
    let mut series: Vec<i64> = Vec::new();
    if q.group_series {
        for item in &items {
            if series.last() != Some(&item.tmdb_id) && !series.contains(&item.tmdb_id) {
                series.push(item.tmdb_id);
            }
        }
    }
    let entries = if q.group_series { series.len() as i64 } else { items.len() as i64 };
    let has_more = entries > q.page_size;
    if has_more {
        if q.group_series {
            let extra = *series.last().expect("more than a page");
            items.retain(|i| i.tmdb_id != extra);
        } else {
            items.truncate(q.page_size as usize);
        }
    }
    let total = (!has_more && (entries > 0 || q.page == 1)).then(|| (q.page - 1) * q.page_size + entries);
    Ok(BrowsePage { total, page: q.page, page_size: q.page_size, has_more, items })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn open_sql_is_aliased() {
        assert_eq!(
            open_request_sql("k"),
            "k.status = 'open' AND k.match_status <> 'dismissed' AND k.withdrawn_at IS NULL \
             AND k.fulfilled_release_id IS NULL"
        );
    }

    #[test]
    fn every_placeholder_is_bound() {
        let mut q = BrowseQuery::new("tv", "res=1080p");
        q.genre_id = Some(1);
        q.year_from = Some(2000);
        q.year_to = Some(2010);
        q.requested_only = true;
        q.group_series = true;
        let named = build(&q);
        assert!(!named.sql.contains(":variant") && !named.sql.contains(":mt") && !named.sql.contains(":limit"));
    }
}
