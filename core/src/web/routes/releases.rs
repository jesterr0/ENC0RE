//! Members' releases list: the group's recorded releases and where each was
//! seen (the Python core's `enc0re.web.routes.releases`).

use axum::extract::{RawQuery, State};
use axum::routing::get;
use axum::{Json, Router};
use serde::Serialize;

use super::catalog::{QualifierOut, QualifierValueOut};
use crate::error::{ApiResult, ValidationErrors};
use crate::releases::{ReleaseFilter, ReleaseRow, list_releases};
use crate::variants::current_profile;
use crate::web::extract::{check_range, query_int};
use crate::web::session::CurrentUser;
use crate::web::AppState;

pub fn router() -> Router<AppState> {
    Router::new().route("/releases", get(releases))
}

#[derive(Serialize, sqlx::FromRow)]
struct SourceRef {
    name: String,
    label: String,
}

#[derive(Serialize)]
struct VariantRef {
    key: String,
    label: String,
}

#[derive(Serialize)]
struct ReleasePage {
    items: Vec<ReleaseRow>,
    total: i64,
    page: i64,
    page_size: i64,
    // For the filters.
    sources: Vec<SourceRef>,
    variants: Vec<VariantRef>,
    qualifiers: Vec<QualifierOut>,
}

fn check_max_len(errors: &mut ValidationErrors, name: &str, value: Option<&str>, max: usize) {
    if value.is_some_and(|v| v.chars().count() > max) {
        errors.push(&["query", name], "string_too_long", format!("String should have at most {max} characters"));
    }
}

/// `qualifier` is repeated, one `key=value` each (`qualifier=cut=directors`);
/// `key=` (no value) keeps only releases without that qualifier.
async fn releases(
    State(state): State<AppState>,
    CurrentUser(_): CurrentUser,
    RawQuery(raw): RawQuery,
) -> ApiResult<Json<ReleasePage>> {
    let pairs: Vec<(String, String)> =
        url::form_urlencoded::parse(raw.unwrap_or_default().as_bytes()).into_owned().collect();
    let one = |name: &str| pairs.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let qualifiers: Vec<String> = pairs.iter().filter(|(k, _)| k == "qualifier").map(|(_, v)| v.clone()).collect();
    let f = ReleaseFilter {
        q: one("q"),
        media_type: one("media_type"),
        variant_key: one("variant_key"),
        seen_on: one("seen_on"),
        not_seen_on: one("not_seen_on"),
        qualifiers,
    };
    let mut errors = ValidationErrors::default();
    check_max_len(&mut errors, "q", f.q.as_deref(), 100);
    if f.media_type.as_deref().is_some_and(|m| m != "movie" && m != "tv") {
        errors.push(&["query", "media_type"], "literal_error", "Input should be 'movie' or 'tv'");
    }
    check_max_len(&mut errors, "variant_key", f.variant_key.as_deref(), 255);
    check_max_len(&mut errors, "seen_on", f.seen_on.as_deref(), 32);
    check_max_len(&mut errors, "not_seen_on", f.not_seen_on.as_deref(), 32);
    if f.qualifiers.len() > 8 {
        errors.push(
            &["query", "qualifier"],
            "too_long",
            format!("List should have at most 8 items after validation, not {}", f.qualifiers.len()),
        );
    }
    let page = query_int(&mut errors, "page", one("page").as_deref());
    check_range(&mut errors, "page", page, 1, 100_000);
    let page_size = query_int(&mut errors, "page_size", one("page_size").as_deref());
    check_range(&mut errors, "page_size", page_size, 1, 100);
    errors.finish()?;
    let (page, page_size) = (page.unwrap_or(1), page_size.unwrap_or(50));

    let mut db = state.pool.acquire().await?;
    let (total, items) = list_releases(&mut db, &f, page, page_size).await?;
    let profile = current_profile(&mut db).await?;
    let sources: Vec<SourceRef> = sqlx::query_as("SELECT name, label FROM release_source ORDER BY label")
        .fetch_all(&mut *db)
        .await?;
    Ok(Json(ReleasePage {
        items,
        total,
        page,
        page_size,
        sources,
        variants: profile.variants.iter().map(|v| VariantRef { key: v.key.clone(), label: v.label.clone() }).collect(),
        qualifiers: profile
            .definition
            .qualifiers
            .iter()
            .map(|q| QualifierOut {
                key: q.key.clone(),
                label: q.label.clone(),
                values: q
                    .values
                    .iter()
                    .map(|v| QualifierValueOut { key: v.key.clone(), label: v.label.clone(), aliases: vec![], custom: false })
                    .collect(),
            })
            .collect(),
    }))
}
