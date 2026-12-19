//! Command line entry point: `enc0re <command>`.
//!
//! Mirrors the Python core's `enc0re.cli`. Commands are ported one at a time;
//! see `core/PORTING.md` for what is done.

mod activity;
mod auth;
mod blocks;
mod branding;
mod catalog;
mod checklists;
mod claiming;
mod cli;
mod config;
mod consumers;
mod contribution;
mod css;
mod db;
mod error;
mod imports;
mod inbox;
mod labels;
mod log_handler;
mod logs;
mod markdown;
mod ingest;
mod matching;
mod models;
mod ops;
mod outbox;
mod releases;
mod settings;
mod sql;
mod stats;
mod time;
mod theming;
mod tracker_requests;
mod variants;
mod version;
mod web;
mod worker;

use std::net::SocketAddr;
use std::process::ExitCode;

use clap::{Parser, Subcommand};

use crate::config::Config;

#[derive(Parser)]
#[command(name = "enc0re", version = version::CORE_VERSION, about = "Enc0re core")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Kept for scripts: this core loads no extensions in process.
    Check,
    /// Kept for scripts: this core loads no extensions in process.
    Extensions,
    /// Apply database migrations, then seed branding from ENC0RE_BRANDING_*.
    Migrate,
    /// Take over a database the Python core created (at Alembic 0042).
    AdoptDatabase,
    /// Migrate, then run the web server.
    Web {
        #[arg(long, default_value = "0.0.0.0")]
        host: String,
        #[arg(long, default_value_t = 8080)]
        port: u16,
        /// Start without applying migrations (for operators who run them separately).
        #[arg(long)]
        no_migrate: bool,
    },
    /// Migrate, then run the background worker.
    Worker {
        #[arg(long)]
        no_migrate: bool,
        /// Run one core task once and exit (claim-expiry, release-matching, ...).
        #[arg(long)]
        task: Option<String>,
    },
    /// Create an Admin account (prompts for the password, or ENC0RE_NEW_PASSWORD).
    CreateAdmin { username: String },
    /// Create a Manager, or the first Admin on an empty database.
    CreateManager { username: String },
    /// Deactivate an account and revoke access.
    DisableUser { username: String },
    /// Reactivate an account.
    EnableUser { username: String },
    /// Set a new password for an active account.
    ResetPassword { username: String },
    /// Turn off a member's two-factor login.
    ResetTwoFactor { username: String },
    /// Promote an existing active account to Admin.
    PromoteAdmin { username: String },
    /// Create accounts from a CSV (another site's).
    ImportMembers {
        /// CSV file, or - for standard input.
        file: String,
        /// Check and report; change nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// Add dated contribution entries from a CSV (another site's points).
    ImportContribution {
        /// CSV file, or - for standard input.
        file: String,
        /// Check and report; change nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// Refresh the catalog projection from TMDB-Service now.
    CatalogRefresh,
    /// Match stored sightings again (after a parser fix).
    Reparse {
        /// Only sightings in review.
        #[arg(long)]
        unresolved: bool,
    },
}

#[tokio::main]
async fn main() -> ExitCode {
    let cli = Cli::parse();
    let config = match Config::from_env() {
        Ok(config) => config,
        Err(err) => {
            eprintln!("configuration error: {err}");
            return ExitCode::from(2);
        }
    };
    init_logging(&config);
    match run(cli.command, config).await {
        Ok(code) => ExitCode::from(code),
        Err(err) => {
            tracing::error!("{err:#}");
            ExitCode::FAILURE
        }
    }
}

/// `migrate`: apply migrations, then seed branding from the environment.
async fn migrate(pool: &sqlx::PgPool, config: &Config) -> anyhow::Result<()> {
    db::migrate(pool).await?;
    println!("database is up to date");
    let seeded = branding::seed_from_env(pool, config).await?;
    if !seeded.is_empty() {
        println!("branding seeded from environment: {}", seeded.join(", "));
    }
    Ok(())
}

async fn run(command: Command, config: Config) -> anyhow::Result<u8> {
    match command {
        Command::Check => {
            println!("enc0re {}: this core loads no extensions in process", version::CORE_VERSION);
        }
        Command::Extensions => {
            println!("No extensions installed: this core loads none in process (sources and consumers connect over HTTP).");
        }
        Command::Migrate => {
            let pool = db::connect(&config).await?;
            migrate(&pool, &config).await?;
        }
        Command::AdoptDatabase => {
            let pool = db::connect(&config).await?;
            db::adopt(&pool).await?;
            db::migrate(&pool).await?;
            println!("database adopted and up to date");
        }
        Command::CatalogRefresh => {
            match catalog::sync::refresh_catalog(&config.database_url, &config.catalog_database_url).await? {
                Some(s) => println!("{{'titles': {}, 'seasons': {}, 'seconds': {:?}}}", s.titles, s.seasons, s.seconds),
                None => println!("another refresh is already running"),
            }
        }
        Command::Web { host, port, no_migrate } => {
            let pool = db::connect(&config).await?;
            if !no_migrate {
                migrate(&pool, &config).await?;
            }
            let addr: SocketAddr = format!("{host}:{port}").parse()?;
            log_handler::install(pool.clone(), "web", log_handler::parse_level(&config.log_db_level));
            let served = web::serve(config, pool, addr).await;
            log_handler::uninstall().await;
            served?;
        }
        Command::Worker { no_migrate, task } => {
            let pool = db::connect(&config).await?;
            if !no_migrate {
                migrate(&pool, &config).await?;
            }
            let Some(task) = task else {
                log_handler::install(pool.clone(), "worker", log_handler::parse_level(&config.log_db_level));
                worker::run_forever(pool, config).await;
                log_handler::uninstall().await;
                return Ok(0);
            };
            if let Some(failure) = worker::run_task(&pool, &task).await? {
                anyhow::bail!(failure);
            }
        }
        Command::CreateAdmin { username } => return cli::create_user(&db::connect(&config).await?, &username, true).await,
        Command::CreateManager { username } => return cli::create_user(&db::connect(&config).await?, &username, false).await,
        Command::DisableUser { username } => return cli::set_user_active(&db::connect(&config).await?, &username, false).await,
        Command::EnableUser { username } => return cli::set_user_active(&db::connect(&config).await?, &username, true).await,
        Command::ResetPassword { username } => return cli::reset_password(&db::connect(&config).await?, &username).await,
        Command::ResetTwoFactor { username } => return cli::reset_two_factor(&db::connect(&config).await?, &username).await,
        Command::PromoteAdmin { username } => return cli::promote_admin(&db::connect(&config).await?, &username).await,
        Command::ImportMembers { file, dry_run } => {
            return cli::import_members(&db::connect(&config).await?, &file, dry_run).await;
        }
        Command::ImportContribution { file, dry_run } => {
            return cli::import_contribution(&db::connect(&config).await?, &file, dry_run).await;
        }
        Command::Reparse { unresolved } => return cli::reparse(&db::connect(&config).await?, unresolved).await,
    }
    Ok(0)
}

fn init_logging(config: &Config) {
    use tracing_subscriber::EnvFilter;
    let filter = EnvFilter::try_from_env("RUST_LOG")
        .unwrap_or_else(|_| EnvFilter::new(config.log_level.to_lowercase()));
    use tracing_subscriber::layer::SubscriberExt;
    use tracing_subscriber::util::SubscriberInitExt;
    tracing_subscriber::registry()
        .with(filter)
        .with(tracing_subscriber::fmt::layer().with_writer(std::io::stderr))
        .with(log_handler::DbLogLayer)
        .init();
}
