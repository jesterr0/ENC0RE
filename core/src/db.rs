//! Database pool and migrations.
//!
//! Migrations live in `core/migrations` and are embedded in the binary.
//! `0001_baseline.sql` is the Python core's schema at Alembic revision 0042;
//! later files change it. sqlx serializes concurrent runs with an advisory
//! lock, so web and worker can start together.

use std::time::Duration;

use anyhow::Context;
use sqlx::postgres::{PgPool, PgPoolOptions};

use crate::config::Config;

pub static MIGRATOR: sqlx::migrate::Migrator = sqlx::migrate!("./migrations");

pub async fn connect(config: &Config) -> anyhow::Result<PgPool> {
    PgPoolOptions::new()
        .max_connections(16)
        .acquire_timeout(Duration::from_secs(10))
        // Like SQLAlchemy's pool_pre_ping: never hand out a dead connection.
        .test_before_acquire(true)
        .connect(&config.database_url)
        .await
        .context("connecting to ENC0RE_DATABASE_URL")
}

pub async fn migrate(pool: &PgPool) -> anyhow::Result<()> {
    refuse_alembic_database(pool).await?;
    MIGRATOR.run(pool).await.context("applying migrations")?;
    Ok(())
}

/// The Alembic revision the baseline migration reproduces.
pub const BASELINE_ALEMBIC_REVISION: &str = "0042";

/// Take over a database the Python core created: it must be at the baseline's
/// Alembic revision. Records the baseline as applied, without running it, and
/// drops `alembic_version`. Later migrations then run as usual.
pub async fn adopt(pool: &PgPool) -> anyhow::Result<()> {
    let mut tx = pool.begin().await?;
    let exists: bool =
        sqlx::query_scalar("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            .fetch_one(&mut *tx)
            .await?;
    if !exists {
        anyhow::bail!("no alembic_version table: this is not a Python core database");
    }
    let revision: Option<String> =
        sqlx::query_scalar("SELECT version_num FROM alembic_version").fetch_optional(&mut *tx).await?;
    if revision.as_deref() != Some(BASELINE_ALEMBIC_REVISION) {
        anyhow::bail!(
            "the database is at Alembic revision {}, not {BASELINE_ALEMBIC_REVISION}: \
             upgrade it with the last Python release first",
            revision.as_deref().unwrap_or("(none)")
        );
    }
    let baseline = MIGRATOR.iter().next().context("no baseline migration embedded")?;
    // The table sqlx itself would create (sqlx-postgres, migrate.rs).
    sqlx::query(
        "CREATE TABLE IF NOT EXISTS _sqlx_migrations (\
             version BIGINT PRIMARY KEY, \
             description TEXT NOT NULL, \
             installed_on TIMESTAMPTZ NOT NULL DEFAULT now(), \
             success BOOLEAN NOT NULL, \
             checksum BYTEA NOT NULL, \
             execution_time BIGINT NOT NULL)",
    )
    .execute(&mut *tx)
    .await?;
    sqlx::query(
        "INSERT INTO _sqlx_migrations (version, description, success, checksum, execution_time) \
         VALUES ($1, $2, true, $3, 0)",
    )
    .bind(baseline.version)
    .bind(&*baseline.description)
    .bind(&*baseline.checksum)
    .execute(&mut *tx)
    .await?;
    sqlx::query("DROP TABLE alembic_version").execute(&mut *tx).await?;
    tx.commit().await?;
    Ok(())
}

/// A database the Python core created has `alembic_version` and no sqlx
/// history. Running the baseline over it would fail halfway; say what to do.
async fn refuse_alembic_database(pool: &PgPool) -> anyhow::Result<()> {
    let (alembic, sqlx_history): (bool, bool) = sqlx::query_as(
        "SELECT to_regclass('public.alembic_version') IS NOT NULL, \
                to_regclass('public._sqlx_migrations') IS NOT NULL",
    )
    .fetch_one(pool)
    .await?;
    if alembic && !sqlx_history {
        anyhow::bail!(
            "this database was created by the Python core (it has alembic_version). \
             Upgrade it to Alembic 0042 with the last Python release, then run \
             `enc0re adopt-database` (core/PORTING.md, \"Moving an install\")"
        );
    }
    Ok(())
}
