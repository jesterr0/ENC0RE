//! Keep this process's warnings and errors in `log_entry` for Settings → Logs
//! (the Python core's `DbLogHandler` and `logs.install`, for `web` and
//! `worker`).
//!
//! A tracing layer that must never slow down, break or recurse into the code
//! that logs: an event is only queued, and a task writes batches. When the
//! database is down the batch is dropped and one line goes to stderr (at most
//! once a minute). Standard output is unchanged.
//!
//! The logger name is the event's target with `::` written as `.`, so
//! `enc0re::matching::queue` is stored as Python's `enc0re.matching.queue`.

use std::collections::VecDeque;
use std::fmt::Write as _;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use sqlx::PgPool;
use tokio::sync::Notify;
use tracing::field::{Field, Visit};
use tracing::{Event, Level, Subscriber};
use tracing_subscriber::layer::{Context, Layer};

use crate::logs::{self, Collapser, Entry};

const QUEUE_SIZE: usize = 1_000;
const BATCH_SIZE: usize = 100;
const FLUSH_INTERVAL: Duration = Duration::from_secs(2);
const ERROR_REPORT_INTERVAL: Duration = Duration::from_secs(60);
/// Never recorded: the database layer (a failing insert would log another
/// failure) and this module.
const IGNORED_ROOTS: &[&str] = &["sqlx"];
const IGNORED_LOGGERS: &[&str] = &["enc0re.log_handler", "enc0re.logs"];

struct Shared {
    component: String,
    min_level: i16,
    queue: Mutex<VecDeque<Entry>>,
    notify: Notify,
}

static INSTALLED: OnceLock<Arc<Shared>> = OnceLock::new();
static WRITER: Mutex<Option<tokio::task::JoinHandle<()>>> = Mutex::new(None);
static STOP: Notify = Notify::const_new();

/// Python's logging number for a tracing level.
fn level_number(level: &Level) -> i16 {
    match *level {
        Level::ERROR => logs::ERROR,
        Level::WARN => logs::WARNING,
        Level::INFO => 20,
        _ => 10,
    }
}

/// `ENC0RE_LOG_DB_LEVEL` (INFO, WARNING or ERROR) as a logging number.
pub fn parse_level(name: &str) -> i16 {
    match name {
        "INFO" => 20,
        "ERROR" => logs::ERROR,
        _ => logs::WARNING,
    }
}

/// The layer that queues events once `install` has run; before, it does nothing.
pub struct DbLogLayer;

#[derive(Default)]
struct MessageVisitor {
    message: String,
    fields: String,
}

impl Visit for MessageVisitor {
    fn record_str(&mut self, field: &Field, value: &str) {
        if field.name() == "message" {
            self.message.push_str(value);
        } else {
            let _ = write!(self.fields, " {}={value}", field.name());
        }
    }

    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        if field.name() == "message" {
            let _ = write!(self.message, "{value:?}");
        } else {
            let _ = write!(self.fields, " {}={value:?}", field.name());
        }
    }
}

impl<S: Subscriber> Layer<S> for DbLogLayer {
    fn on_event(&self, event: &Event<'_>, _ctx: Context<'_, S>) {
        let Some(shared) = INSTALLED.get() else { return };
        let meta = event.metadata();
        let level = level_number(meta.level());
        if level < shared.min_level {
            return;
        }
        let logger = meta.target().replace("::", ".");
        let root = logger.split('.').next().unwrap_or("");
        if IGNORED_ROOTS.contains(&root) || IGNORED_LOGGERS.contains(&logger.as_str()) {
            return;
        }
        let mut visitor = MessageVisitor::default();
        event.record(&mut visitor);
        let message = visitor.message + &visitor.fields;
        let entry = Entry::new(Utc::now(), level, &shared.component, &logger, &message, None, None);
        let Ok(mut queue) = shared.queue.lock() else { return };
        if queue.len() >= QUEUE_SIZE {
            queue.pop_front(); // drop the oldest
        }
        queue.push_back(entry);
        drop(queue);
        shared.notify.notify_one();
    }
}

/// Start storing this process's events at `level` and above as `component`.
/// Call once, inside the runtime; a second call does nothing.
pub fn install(pool: PgPool, component: &str, level: i16) {
    let shared = Arc::new(Shared {
        component: component.to_owned(),
        min_level: level,
        queue: Mutex::new(VecDeque::new()),
        notify: Notify::new(),
    });
    if INSTALLED.set(shared.clone()).is_err() {
        return;
    }
    let handle = tokio::spawn(write_loop(pool, shared));
    if let Ok(mut writer) = WRITER.lock() {
        *writer = Some(handle);
    }
}

/// Store what is still queued, then stop the writer. For the end of the process.
pub async fn uninstall() {
    let handle = WRITER.lock().ok().and_then(|mut w| w.take());
    if let Some(handle) = handle {
        STOP.notify_one();
        let _ = tokio::time::timeout(FLUSH_INTERVAL * 3, handle).await;
    }
}

fn take_batch(shared: &Shared) -> Vec<Entry> {
    let Ok(mut queue) = shared.queue.lock() else { return Vec::new() };
    let n = queue.len().min(BATCH_SIZE);
    queue.drain(..n).collect()
}

async fn write_loop(pool: PgPool, shared: Arc<Shared>) {
    let mut collapser = Collapser::new(false);
    let mut last_report: Option<Instant> = None;
    let mut stopping = false;
    loop {
        if !stopping {
            tokio::select! {
                () = shared.notify.notified() => {},
                () = STOP.notified() => stopping = true,
                () = tokio::time::sleep(FLUSH_INTERVAL) => {},
            }
        }
        loop {
            let batch = take_batch(&shared);
            if batch.is_empty() {
                break;
            }
            let count = batch.len();
            if let Err(err) = store(&pool, &mut collapser, batch).await {
                // The collapser may now point at rows that were rolled back.
                collapser = Collapser::new(false);
                if last_report.is_none_or(|t| t.elapsed() >= ERROR_REPORT_INTERVAL) {
                    last_report = Some(Instant::now());
                    eprintln!("enc0re.logs: dropped {count} log entries ({err})");
                }
            }
        }
        if stopping {
            return;
        }
    }
}

async fn store(pool: &PgPool, collapser: &mut Collapser, batch: Vec<Entry>) -> sqlx::Result<()> {
    let mut tx = pool.begin().await?;
    collapser.write(&mut tx, batch).await?;
    tx.commit().await
}
