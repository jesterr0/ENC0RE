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
        Command::Web { host, port, no_migrate } => {
            let pool = db::connect(&config).await?;
            if !no_migrate {
                db::migrate(&pool).await?;
            }
            let addr: SocketAddr = format!("{host}:{port}").parse()?;
            web::serve(config, pool, addr).await?;
        }
        Command::Worker { no_migrate, task } => {
            let pool = db::connect(&config).await?;
            if !no_migrate {
                db::migrate(&pool).await?;
            }
            let Some(task) = task else {
                anyhow::bail!("the worker loop is not ported yet; run one task with --task (core/PORTING.md)");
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
    tracing_subscriber::fmt().with_env_filter(filter).init();
}
