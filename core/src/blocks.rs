//! Managers' blocks on new claims (the Python core's `enc0re.blocks`,
//! docs/scope/blocked-titles.md).

use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::time::Ts;

#[derive(Clone, Debug, Serialize, FromRow)]
pub struct TitleBlock {
    pub id: i64,
    #[serde(skip)]
    pub media_type: String,
    #[serde(skip)]
    pub tmdb_id: i64,
    /// None: the whole title is blocked.
    pub season_number: Option<i32>,
    pub reason: String,
    pub blocked_at: Ts,
}

const COLUMNS: &str = "id, media_type, tmdb_id, season_number, reason, blocked_at";

/// The block that stops a claim on this unit, whole-title block first.
pub async fn covering(
    db: &mut PgConnection,
    media_type: &str,
    tmdb_id: i64,
    season_number: Option<i32>,
) -> sqlx::Result<Option<TitleBlock>> {
    sqlx::query_as(&format!(
        "SELECT {COLUMNS} FROM title_block WHERE media_type = $1 AND tmdb_id = $2 \
         AND (season_number IS NULL OR season_number = $3) \
         ORDER BY season_number NULLS FIRST LIMIT 1"
    ))
    .bind(media_type)
    .bind(tmdb_id)
    .bind(season_number)
    .fetch_optional(db)
    .await
}

/// Every block on a title, whole-title block first, then by season.
pub async fn for_title(db: &mut PgConnection, media_type: &str, tmdb_id: i64) -> sqlx::Result<Vec<TitleBlock>> {
    sqlx::query_as(&format!(
        "SELECT {COLUMNS} FROM title_block WHERE media_type = $1 AND tmdb_id = $2 \
         ORDER BY season_number NULLS FIRST"
    ))
    .bind(media_type)
    .bind(tmdb_id)
    .fetch_all(db)
    .await
}
