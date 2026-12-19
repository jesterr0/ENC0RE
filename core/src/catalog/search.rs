//! Title search over the catalog projection (the Python core's
//! `enc0re.catalog.search`, whose docstring explains the ranking).
//!
//! Matching works on `catalog_title.search_key` (titles folded by the database
//! function `enc0re_fold`). score = ln(1 + popularity) - penalty, where the
//! penalty is 0 for the whole title, 1 for a prefix, 1.5 for a word start and
//! 2.5 anywhere else. A trailing year narrows; links and IDs look titles up.

use std::sync::LazyLock;

use chrono::NaiveDate;
use regex::Regex;
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::releases::counts_sql;
use crate::sql::{Named, Param};

pub const MAX_LIMIT: i64 = 50;
/// The fewest folded characters for a match anywhere in a title.
pub const MIN_CONTAINS: usize = 3;
const EXACT_CANDIDATES: i64 = 50;
const CONTAINS_CANDIDATES: i64 = 200;

static TMDB_LINK: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)themoviedb\.org/(movie|tv)/(\d+)").unwrap());
static TYPED_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)^\s*(movie|tv)\s*[/:]\s*(\d+)\s*$").unwrap());
static TMDB_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)^\s*tmdb\s*[:#]?\s*(\d+)\s*$").unwrap());
static IMDB_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)\b(tt\d{5,10})\b").unwrap());
static TRAILING_YEAR: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(.*?\S)[\s.]*[(\[]?((?:18|19|20|21)\d\d)[)\]]?\s*$").unwrap());

#[derive(Clone, Debug, Serialize, FromRow)]
pub struct SearchHit {
    pub media_type: String,
    pub tmdb_id: i64,
    pub title: Option<String>,
    pub original_title: Option<String>,
    pub release_date: Option<NaiveDate>,
    pub poster_path: Option<String>,
    /// Series only: TMDB's seasons, specials not counted.
    pub season_count: Option<i64>,
    /// Active claims on the title, any season or variant.
    pub active_claims: i64,
    /// Releases that count, any season or variant.
    pub releases: i64,
    /// A manager blocked new claims on the whole title.
    pub blocked: bool,
}

/// What the search box held: a direct lookup, or text with an optional year.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ParsedQuery {
    pub text: String,
    pub base: Option<String>,
    pub year: Option<i32>,
    pub media_type: Option<String>,
    pub tmdb_id: Option<i64>,
    pub imdb_id: Option<String>,
}

pub fn parse(q: &str) -> ParsedQuery {
    let q = q.trim();
    let id = |s: &str| s.parse::<i64>().ok();
    if let Some(m) = TMDB_LINK.captures(q) {
        return ParsedQuery { media_type: Some(m[1].to_lowercase()), tmdb_id: id(&m[2]), ..Default::default() };
    }
    if let Some(m) = TYPED_ID.captures(q) {
        return ParsedQuery { media_type: Some(m[1].to_lowercase()), tmdb_id: id(&m[2]), ..Default::default() };
    }
    if let Some(m) = TMDB_ID.captures(q) {
        return ParsedQuery { tmdb_id: id(&m[1]), ..Default::default() };
    }
    if let Some(m) = IMDB_ID.captures(q) {
        return ParsedQuery { imdb_id: Some(m[1].to_lowercase()), ..Default::default() };
    }
    if let Some(m) = TRAILING_YEAR.captures(q) {
        return ParsedQuery {
            text: q.into(),
            base: Some(m[1].to_owned()),
            year: m[2].parse().ok(),
            ..Default::default()
        };
    }
    ParsedQuery { text: q.into(), ..Default::default() }
}

/// SQL: how far row t is from matching the folded text `key` (NULL: no match).
fn penalty(key: &str) -> String {
    let words = "(' ' || replace(lower(public.unaccent('public.unaccent'::regdictionary, \
                 coalesce(t.title, '') || ' ' || coalesce(t.original_title, ''))), '&', 'and')) \
                 COLLATE pg_c_utf8";
    let word_start = format!(r"'[\W_]' || regexp_replace({key}, '(.)', '\1[\W_]*', 'g')");
    format!(
        "CASE
        WHEN split_part(t.search_key, '|', 1) = {key}
          OR split_part(t.search_key, '|', 2) = {key} THEN 0
        WHEN t.search_key LIKE {key} || '%' OR t.search_key LIKE '%|' || {key} || '%' THEN 1
        WHEN length({key}) >= {MIN_CONTAINS} AND {words} ~ ({word_start}) THEN 1.5
        WHEN length({key}) >= {MIN_CONTAINS} AND t.search_key LIKE '%' || {key} || '%' THEN 2.5
    END"
    )
}

fn state_columns() -> String {
    let same = "x.media_type = t.media_type AND x.tmdb_id = t.tmdb_id";
    format!(
        "CASE WHEN t.media_type = 'tv' THEN
            (SELECT count(*) FROM catalog_season s
              WHERE s.series_id = t.tmdb_id AND s.season_number > 0) END AS season_count,
        (SELECT count(*) FROM claim x WHERE x.state = 'active' AND {same}) AS active_claims,
        (SELECT count(*) FROM release x WHERE {same} AND {}) AS releases,
        EXISTS (SELECT 1 FROM title_block x WHERE {same} AND x.season_number IS NULL) AS blocked",
        counts_sql("x")
    )
}

const COLUMNS: &str = "t.media_type, t.tmdb_id, t.title, t.original_title, t.release_date, t.poster_path";

fn lookup_sql(p: &ParsedQuery, params: &mut Vec<(&'static str, Param)>) -> String {
    let mut wh = if let Some(imdb) = &p.imdb_id {
        params.push(("imdb", Param::Text(imdb.clone())));
        "t.imdb_id = :imdb".to_owned()
    } else {
        params.push(("id", Param::I64(p.tmdb_id.unwrap_or_default())));
        "t.tmdb_id = :id".to_owned()
    };
    if p.imdb_id.is_none() {
        if let Some(mt) = &p.media_type {
            wh.push_str(" AND t.media_type = :mt");
            params.push(("mt", Param::Text(mt.clone())));
        }
    }
    format!(
        "SELECT {COLUMNS}, {} FROM catalog_title t
        WHERE {wh} AND t.media_type = ANY(:mts)
        ORDER BY t.popularity DESC NULLS LAST, t.media_type LIMIT :limit",
        state_columns()
    )
}

fn text_sql(p: &ParsedQuery, params: &mut Vec<(&'static str, Param)>) -> String {
    let q = "enc0re_fold(:q)";
    params.push(("q", Param::Text(p.text.clone())));
    let in_scope = "c.media_type = ANY(:mts)";
    let mut branches = vec![
        format!(
            "(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND length({q}) > 0
              AND (c.search_key LIKE {q} || '|%' OR c.search_key LIKE '%|' || {q})
            ORDER BY c.popularity DESC NULLS LAST LIMIT {EXACT_CANDIDATES})"
        ),
        format!(
            "(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND length({q}) >= {MIN_CONTAINS}
              AND c.search_key LIKE '%' || {q} || '%'
            ORDER BY c.popularity DESC NULLS LAST LIMIT {CONTAINS_CANDIDATES})"
        ),
    ];
    let mut pen = penalty(q);
    if let (Some(base_text), Some(year_value)) = (&p.base, p.year) {
        let base = "enc0re_fold(:base)";
        params.push(("base", Param::Text(base_text.clone())));
        params.push(("year", Param::I32(year_value)));
        let year = |a: &str| format!("extract(year FROM {a}.release_date) = :year");
        branches.push(format!(
            "(SELECT c.media_type, c.tmdb_id FROM catalog_title c
            WHERE {in_scope} AND {} AND length({base}) > 0
              AND c.search_key LIKE '%' || {base} || '%'
            ORDER BY c.popularity DESC NULLS LAST LIMIT {CONTAINS_CANDIDATES})",
            year("c")
        ));
        // least() skips NULL: a row from another year keeps the plain-text penalty.
        pen = format!("least({pen}, CASE WHEN {} THEN ({}) - 0.5 END)", year("t"), penalty(base));
    }
    format!(
        "WITH candidate AS ({}),
        ranked AS (
            SELECT t.*, ln(1 + greatest(coalesce(t.popularity, 0), 0)) - ({pen}) AS score
            FROM candidate JOIN catalog_title t USING (media_type, tmdb_id)
        )
        SELECT {COLUMNS}, {} FROM ranked t
        WHERE t.score IS NOT NULL
        ORDER BY t.score DESC, t.popularity DESC NULLS LAST, t.tmdb_id, t.media_type
        LIMIT :limit",
        branches.join(" UNION "),
        state_columns()
    )
}

/// Titles matching the search box, best first. Empty for blank input.
pub async fn search_titles(
    db: &mut PgConnection,
    q: &str,
    media_types: &[String],
    limit: i64,
) -> sqlx::Result<Vec<SearchHit>> {
    let p = parse(q);
    let mut params: Vec<(&'static str, Param)> = Vec::new();
    let sql = if p.tmdb_id.is_some() || p.imdb_id.is_some() {
        lookup_sql(&p, &mut params)
    } else if !p.text.is_empty() {
        text_sql(&p, &mut params)
    } else {
        return Ok(Vec::new());
    };
    params.push(("mts", Param::TextArray(media_types.to_vec())));
    params.push(("limit", Param::I64(limit)));
    let named = Named::new(&sql, &params);
    sqlx::query_as_with(&named.sql, named.arguments()).fetch_all(db).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_lookups_and_years() {
        assert_eq!(parse("https://www.themoviedb.org/tv/1100-how").tmdb_id, Some(1100));
        assert_eq!(parse("https://www.themoviedb.org/tv/1100-how").media_type.as_deref(), Some("tv"));
        assert_eq!(parse(" Movie / 603 ").media_type.as_deref(), Some("movie"));
        assert_eq!(parse("tmdb:1100"), ParsedQuery { tmdb_id: Some(1100), ..Default::default() });
        assert_eq!(parse("imdb.com/title/TT1826940/").imdb_id.as_deref(), Some("tt1826940"));
        let p = parse("Dune (2021)");
        assert_eq!((p.base.as_deref(), p.year, p.text.as_str()), (Some("Dune"), Some(2021), "Dune (2021)"));
        assert_eq!(parse("new girl 2011").base.as_deref(), Some("new girl"));
        assert_eq!(parse("2012").year, None);
        assert_eq!(parse("   "), ParsedQuery::default());
    }

    #[test]
    fn regex_backslashes_reach_sql() {
        assert!(penalty("x").contains(r"'\1[\W_]*'"));
    }
}
