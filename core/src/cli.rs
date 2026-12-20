//! The operator commands of `enc0re` (the Python core's `enc0re.cli`): account
//! recovery, imports and reparsing. Each returns the process exit code: 0 done,
//! 1 refused, 2 a bad password.

use std::io::{BufRead, Write};

use serde_json::{Map, json};
use sqlx::PgPool;

use crate::activity::{self, Target};
use crate::auth::access::{has_other_active_admin, lock_member_access, revoke_member_credentials, set_member_access};
use crate::auth::passwords::{hash_password, password_problem};
use crate::auth::totp;
use crate::web::pyval::py_repr;
use crate::imports::{self, ImportFailure, plain_number};
use crate::models::{Role, User};

/// `create-admin` and `create-manager`. The first account is always an Admin.
pub async fn create_user(pool: &PgPool, username: &str, admin: bool) -> anyhow::Result<u8> {
    let password = match std::env::var("ENC0RE_NEW_PASSWORD") {
        Ok(p) if !p.is_empty() => p,
        _ => getpass("Password: ")?,
    };
    if let Some(problem) = password_problem(&password) {
        eprintln!("{problem}");
        return Ok(2);
    }
    let password_hash = hash_password(&password);
    let mut tx = pool.begin().await?;
    lock_member_access(&mut tx).await?;
    if User::by_username(&mut *tx, username).await?.is_some() {
        eprintln!("user {} already exists", py_repr(username));
        return Ok(1);
    }
    let empty: bool = sqlx::query_scalar("SELECT NOT EXISTS (SELECT 1 FROM app_user)").fetch_one(&mut *tx).await?;
    let role = if empty || admin { Role::Admin } else { Role::Manager };
    let id: i64 = sqlx::query_scalar("INSERT INTO app_user (username, password_hash, role) VALUES ($1, $2, $3) RETURNING id")
        .bind(username)
        .bind(&password_hash)
        .bind(role.as_str())
        .fetch_one(&mut *tx)
        .await?;
    if role == Role::Admin {
        activity::record_plain(&mut tx, None, "member.admin_created", Target::new("member", Some(id), username)).await?;
    }
    tx.commit().await?;
    println!("{} {} created", role.as_str(), py_repr(username));
    Ok(0)
}

/// `promote-admin`: an existing active account becomes an Admin.
pub async fn promote_admin(pool: &PgPool, username: &str) -> anyhow::Result<u8> {
    let mut tx = pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let Some(mut user) = User::by_username(&mut *tx, username).await?.filter(|u| u.is_active) else {
        eprintln!("no active account {}", py_repr(username));
        return Ok(1);
    };
    if !user.is_admin() {
        let changes = Map::from_iter([("role".to_owned(), json!([user.role.as_str(), "admin"]))]);
        let details = Map::from_iter([("changes".to_owned(), changes.into())]);
        activity::record(&mut tx, None, "member.role_changed", Target::member(&user), details).await?;
        set_member_access(&mut tx, &mut user, Role::Admin, true).await?;
    }
    tx.commit().await?;
    println!("{} is an Admin", py_repr(&user.username));
    Ok(0)
}

/// `enable-user` and `disable-user`. Disabling revokes the account's access.
pub async fn set_user_active(pool: &PgPool, username: &str, active: bool) -> anyhow::Result<u8> {
    let state = if active { "enabled" } else { "disabled" };
    let mut tx = pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let Some(mut user) = User::by_username(&mut *tx, username).await? else {
        eprintln!("no user {}", py_repr(username));
        return Ok(1);
    };
    if user.is_active == active {
        println!("{} is already {state}", py_repr(&user.username));
        return Ok(0);
    }
    if !active && user.is_admin() && !has_other_active_admin(&mut tx, &user).await? {
        eprintln!("The group must keep at least one active Admin.");
        return Ok(1);
    }
    let action = if active { "member.reactivated" } else { "member.deactivated" };
    activity::record_plain(&mut tx, None, action, Target::member(&user)).await?;
    let role = user.role;
    set_member_access(&mut tx, &mut user, role, active).await?;
    tx.commit().await?;
    println!("{} {state}", py_repr(username));
    Ok(0)
}

/// `reset-password`: a new password for an active account, typed twice.
pub async fn reset_password(pool: &PgPool, username: &str) -> anyhow::Result<u8> {
    let password = getpass("New password: ")?;
    if let Some(problem) = password_problem(&password) {
        eprintln!("{problem}");
        return Ok(2);
    }
    if password != getpass("Confirm new password: ")? {
        eprintln!("passwords do not match");
        return Ok(2);
    }
    let password_hash = hash_password(&password);
    let mut tx = pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let Some(mut user) = User::by_username(&mut *tx, username).await?.filter(|u| u.is_active) else {
        eprintln!("no active account {}", py_repr(username));
        return Ok(1);
    };
    sqlx::query("UPDATE app_user SET password_hash = $2 WHERE id = $1")
        .bind(user.id)
        .bind(&password_hash)
        .execute(&mut *tx)
        .await?;
    revoke_member_credentials(&mut tx, &mut user, None).await?;
    activity::record_plain(&mut tx, None, "member.password_reset", Target::member(&user)).await?;
    tx.commit().await?;
    println!("password reset for {}", py_repr(username));
    Ok(0)
}

/// `reset-two-factor`: recover an account when no Admin is available to reset it.
pub async fn reset_two_factor(pool: &PgPool, username: &str) -> anyhow::Result<u8> {
    let mut tx = pool.begin().await?;
    lock_member_access(&mut tx).await?;
    let Some(mut user) = User::by_username(&mut *tx, username).await? else {
        eprintln!("no user {}", py_repr(username));
        return Ok(1);
    };
    if !user.two_factor_enabled() {
        println!("two-factor login is already off for {}", py_repr(&user.username));
        return Ok(0);
    }
    totp::turn_off(&mut tx, &mut user).await?;
    revoke_member_credentials(&mut tx, &mut user, None).await?;
    tx.commit().await?;
    println!("two-factor login turned off for {}; they are signed out everywhere", py_repr(username));
    Ok(0)
}

/// The file's text, or standard input for `-`.
fn read_input(path: &str) -> anyhow::Result<String> {
    use anyhow::Context;
    if path == "-" {
        let mut text = String::new();
        std::io::Read::read_to_string(&mut std::io::stdin(), &mut text)?;
        return Ok(text);
    }
    std::fs::read_to_string(path).with_context(|| format!("cannot read {path}"))
}

/// Problems go to standard error; a malformed file stops as Python's traceback would.
fn report(failure: ImportFailure) -> anyhow::Result<u8> {
    match failure {
        ImportFailure::Problems(problems) => {
            eprintln!("{}", problems.join("\n"));
            eprintln!("nothing imported");
            Ok(1)
        }
        ImportFailure::Malformed(message) => anyhow::bail!(message),
    }
}

/// `import-members FILE [--dry-run]`: accounts from another site's CSV.
pub async fn import_members(pool: &PgPool, file: &str, dry_run: bool) -> anyhow::Result<u8> {
    let rows = match imports::read_members(&read_input(file)?) {
        Ok(rows) => rows,
        Err(failure) => return report(failure),
    };
    let mut tx = pool.begin().await?;
    let result = imports::import_members(&mut tx, &rows, dry_run).await?;
    if dry_run {
        tx.rollback().await?;
    } else {
        tx.commit().await?;
    }
    let verb = if dry_run { "would create" } else { "created" };
    let names = if result.created.is_empty() { "-".to_owned() } else { result.created.join(", ") };
    println!("{verb} {} account(s): {names}", result.created.len());
    if !result.skipped.is_empty() {
        println!("skipped {} that already exist: {}", result.skipped.len(), result.skipped.join(", "));
    }
    if !result.created.is_empty() && !dry_run {
        println!("Their passwords are unknown: send each a password reset link from Members.");
    }
    Ok(0)
}

/// `import-contribution FILE [--dry-run]`: dated adjustments from another site's CSV.
pub async fn import_contribution(pool: &PgPool, file: &str, dry_run: bool) -> anyhow::Result<u8> {
    let rows = match imports::read_contribution(&read_input(file)?) {
        Ok(rows) => rows,
        Err(failure) => return report(failure),
    };
    let mut tx = pool.begin().await?;
    let result = match imports::import_contribution(&mut tx, &rows, dry_run).await {
        Ok(result) => result,
        Err(failure) => return report(failure),
    };
    let ids: Vec<i64> = result.added.iter().map(|(_, id, _)| *id).collect();
    let totals = imports::member_totals(&mut tx, &ids).await?;
    if dry_run {
        tx.rollback().await?;
    } else {
        tx.commit().await?;
    }
    let verb = if dry_run { "would add" } else { "added" };
    let mut added: Vec<_> = result.added.iter().collect();
    added.sort_by_key(|(name, _, _)| name.to_lowercase());
    for (name, id, t) in added {
        let mut line = format!(
            "{name}: {verb} {} entries, {} active and {} all-time",
            t.entries,
            plain_number(&t.active),
            plain_number(&t.all_time)
        );
        if !dry_run {
            let (active, all_time) = totals.get(id).copied().unwrap_or_default();
            line += &format!(" (now {} active, {} all-time)", plain_number(&active), plain_number(&all_time));
        }
        println!("{line}");
    }
    if result.skipped > 0 {
        println!("skipped {} entries imported before", result.skipped);
    }
    if result.added.is_empty() {
        println!("nothing to add");
    }
    Ok(0)
}

/// `reparse [--unresolved]`: match stored sightings again (after a parser fix).
pub async fn reparse(pool: &PgPool, unresolved: bool) -> anyhow::Result<u8> {
    let statuses: &[&str] = if unresolved { &["unresolved"] } else { &["unresolved", "ignored", "matched"] };
    let mut tx = pool.begin().await?;
    let count = crate::matching::queue::requeue(&mut tx, statuses).await?;
    tx.commit().await?;
    println!("{count} sightings queued for matching; the worker picks them up");
    Ok(0)
}

// ---------------------------------------------------------------- password prompt

fn strip_newline(mut line: String) -> anyhow::Result<String> {
    if line.is_empty() {
        anyhow::bail!("no password given (end of input)");
    }
    if line.ends_with('\n') {
        line.pop();
    }
    Ok(line)
}

/// Python's `getpass`: prompt on the terminal with echo off; without one,
/// warn and read a line from standard input.
fn getpass(prompt: &str) -> anyhow::Result<String> {
    #[cfg(unix)]
    if let Some(line) = tty_getpass(prompt)? {
        return strip_newline(line);
    }
    eprintln!("Warning: Password input may be echoed.");
    eprint!("{prompt}");
    std::io::stderr().flush()?;
    let mut line = String::new();
    std::io::stdin().lock().read_line(&mut line)?;
    strip_newline(line)
}

/// The line typed on the controlling terminal, or None when there is none.
#[cfg(unix)]
fn tty_getpass(prompt: &str) -> anyhow::Result<Option<String>> {
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::OpenOptionsExt;

    let Ok(tty) = std::fs::OpenOptions::new().read(true).write(true).custom_flags(libc::O_NOCTTY).open("/dev/tty") else {
        return Ok(None);
    };
    let fd = tty.as_raw_fd();
    // SAFETY: termios is plain data, filled by tcgetattr before use.
    let mut old: libc::termios = unsafe { std::mem::zeroed() };
    if unsafe { libc::tcgetattr(fd, &mut old) } != 0 {
        return Ok(None);
    }
    let mut quiet = old;
    quiet.c_lflag &= !libc::ECHO;
    let mut out = &tty;
    out.write_all(prompt.as_bytes())?;
    out.flush()?;
    unsafe { libc::tcsetattr(fd, libc::TCSAFLUSH, &quiet) };
    let mut line = String::new();
    let read = std::io::BufReader::new(&tty).read_line(&mut line);
    unsafe { libc::tcsetattr(fd, libc::TCSAFLUSH, &old) };
    out.write_all(b"\n")?;
    read?;
    Ok(Some(line))
}
