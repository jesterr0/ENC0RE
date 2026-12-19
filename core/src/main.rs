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
mod config;
mod contribution;
mod css;
mod db;
mod error;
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
    /// Apply database migrations.
    Migrate,
    /// Take over a database the Python core created (at Alembic 0042).
    AdoptDatabase,
    /// Refresh the catalog projection from TMDB-Service now.
    CatalogRefresh,
    /// Migrate, then run the web server.
    Web {
        #[arg(long, default_value = "0.0.0.0")]
        host: String,
        #[arg(long, default_value_t = 8080)]
        port: u16,
        /// Skip migrations (for operators who run them separately).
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
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            tracing::error!("{err:#}");
            ExitCode::FAILURE
        }
    }
}

async fn run(command: Command, config: Config) -> anyhow::Result<()> {
    match command {
        Command::Migrate => {
            let pool = db::connect(&config).await?;
            db::migrate(&pool).await?;
            println!("database is up to date");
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
                db::migrate(&pool).await?;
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
                db::migrate(&pool).await?;
            }
            let Some(task) = task else {
                log_handler::install(pool.clone(), "worker", log_handler::parse_level(&config.log_db_level));
                worker::run_forever(pool, config).await;
                log_handler::uninstall().await;
                return Ok(());
            };
            if let Some(failure) = worker::run_task(&pool, &task).await? {
                anyhow::bail!(failure);
            }
        }
    }
    Ok(())
}

fn init_logging(config: &Config) {
    use tracing_subscriber::EnvFilter;
    let filter = EnvFilter::try_from_env("RUST_LOG")
        .unwrap_or_else(|_| EnvFilter::new(config.log_level.to_lowercase()));
    use tracing_subscriber::layer::SubscriberExt;
    use tracing_subscriber::util::SubscriberInitExt;
    tracing_subscriber::registry()
        .with(filter)
        .with(tracing_subscriber::fmt::layer())
        .with(log_handler::DbLogLayer)
        .init();
}
