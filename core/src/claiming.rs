//! Claim creation, eligibility, editing, cancellation, deletion, renewal and
//! expiry (the Python core's `enc0re.claiming`).
//!
//! `check_work` is the one eligibility calculation: the claim form shows its
//! result and `create_claim` enforces it.
//!
//! Concurrency: claim creation takes the variant-profile lock shared, so a
//! profile change never interleaves with an insert. The member's app_user row
//! is locked FOR UPDATE while counting active claims, so parallel requests from
//! one member can't exceed the limit. Uniqueness comes from the partial unique
//! index uq_claim_active_work; the insert runs in a savepoint and a violation
//! becomes a 409 naming the owner.

use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use serde_json::{Map, json};
use sqlx::{FromRow, PgConnection};

use crate::blocks;
use crate::error::ApiError;
use crate::inbox::send_notice;
use crate::models::User;
use crate::outbox::{self, publish};
use crate::releases::counts_sql;
use crate::settings;
use crate::variants::{PROFILE_LOCK_ID, current_profile};

pub const ACTIVE_WORK_INDEX: &str = "uq_claim_active_work";
/// A season number is the release's own numbering (decision 0002), so any
/// number in the release-source contract's range can be claimed.
pub const MAX_SEASON: i32 = 9999;
pub const MAX_NOTES: usize = 1000;
pub const MAX_PUBLIC_LABEL: usize = 40;

/// A rule stopped the request: `{"detail": {code, message, ...}}`.
pub fn claim_error(status: u16, code: &str, message: impl Into<String>) -> ApiError {
    ApiError::coded(StatusCode::from_u16(status).expect("status"), code, message)
}

#[derive(Clone, Debug, FromRow)]
pub struct Claim {
    pub id: i64,
    pub member_id: i64,
    pub media_type: String,
    pub tmdb_id: i64,
    pub season_number: Option<i32>,
    pub variant_key: String,
    pub title_snapshot: String,
    pub state: String,
    pub created_at: DateTime<Utc>,
    pub renewed_at: Option<DateTime<Utc>>,
    pub expires_at: Option<DateTime<Utc>>,
    pub closed_at: Option<DateTime<Utc>>,
    pub close_reason: Option<String>,
    pub completion_mode: Option<String>,
    pub notes: Option<String>,
    pub public_label: Option<String>,
    pub completion_requested_at: Option<DateTime<Utc>>,
    pub completion_request_reason: Option<String>,
}

pub const CLAIM_COLUMNS: &str = "id, member_id, media_type, tmdb_id, season_number, variant_key, \
    title_snapshot, state, created_at, renewed_at, expires_at, closed_at, close_reason, completion_mode, \
    notes, public_label, completion_requested_at, completion_request_reason";

impl Claim {
    pub async fn by_id(db: &mut PgConnection, id: i64) -> sqlx::Result<Option<Claim>> {
        sqlx::query_as(&format!("SELECT {CLAIM_COLUMNS} FROM claim WHERE id = $1"))
            .bind(id)
            .fetch_optional(db)
            .await
    }
}

/// A unit of work. Movies have season_number None.
#[derive(Clone, Debug, PartialEq)]
pub struct Work {
    pub media_type: String,
    pub tmdb_id: i64,
    pub season_number: Option<i32>,
    pub variant_key: String,
}

#[derive(Clone, Debug)]
pub struct ExistingRelease {
    pub id: i64,
    pub title: String,
    pub first_seen_at: DateTime<Utc>,
}

#[derive(Clone, Debug)]
pub struct Eligibility {
    pub title: String,
    pub variant_label: String,
    pub owner: Option<String>,
    pub owner_since: Option<DateTime<Utc>>,
    pub releases: Vec<ExistingRelease>,
    pub release_rule: String,
    pub active_claims: i64,
    pub claim_limit: Option<i64>,
    /// Seasons only: the season numbers TMDB lists, and whether it lists this one.
    pub listed_seasons: Option<Vec<i32>>,
    pub season_listed: bool,
    /// A manager's block on the title or season.
    pub block_reason: Option<String>,
}

impl Eligibility {
    /// The first rule that stops a claim, ignoring the warn-only release rule.
    pub fn blocked_reason(&self) -> Option<ApiError> {
        if let Some(reason) = &self.block_reason {
            return Some(claim_error(409, "title_blocked", reason.clone()));
        }
        if let Some(owner) = &self.owner {
            return Some(
                claim_error(409, "taken", format!("{owner} already claimed this."))
                    .with_field("owner", owner.clone())
                    .with_field("owner_since", outbox::iso(self.owner_since.as_ref())),
            );
        }
        if let Some(limit) = self.claim_limit
            && self.active_claims >= limit {
            return Some(
                claim_error(
                    409,
                    "limit_reached",
                    format!("You already have {} active claims, the group's limit.", self.active_claims),
                )
                .with_field("limit", limit),
            );
        }
        if !self.releases.is_empty() && self.release_rule == "block" {
            return Some(
                claim_error(409, "release_exists", "A release of this variant already exists.")
                    .with_field("releases", self.releases.len()),
            );
        }
        None
    }

    pub fn needs_confirmation(&self) -> bool {
        !self.releases.is_empty() && self.release_rule == "warn"
    }

    /// The confirmation for a season TMDB doesn't list; None when it does.
    pub fn unlisted_message(&self, season_number: Option<i32>) -> Option<String> {
        let season = season_number.filter(|_| !self.season_listed)?;
        Some(format!(
            "{}. Claim Season {season} anyway? Releases may number seasons differently.",
            describe_seasons(self.listed_seasons.as_deref().unwrap_or_default())
        ))
    }
}

/// "TMDB lists seasons 1–3, 5" (specials left out).
pub fn describe_seasons(numbers: &[i32]) -> String {
    let mut regular: Vec<i32> = numbers.iter().copied().filter(|n| *n > 0).collect();
    regular.sort_unstable();
    if regular.is_empty() {
        return "TMDB lists no seasons for this series".into();
    }
    let mut runs: Vec<(i32, i32)> = Vec::new();
    for n in &regular {
        match runs.last_mut() {
            Some(run) if *n == run.1 + 1 => run.1 = *n,
            _ => runs.push((*n, *n)),
        }
    }
    let text: Vec<String> =
        runs.iter().map(|(a, b)| if a == b { a.to_string() } else { format!("{a}–{b}") }).collect();
    format!("TMDB lists season{} {}", if regular.len() > 1 { "s" } else { "" }, text.join(", "))
}

/// Check scope, variant, and catalog identity: (title, variant label, TMDB's
/// season numbers for a season claim). The series must be in the catalog; the
/// season need not be (decision 0002).
async fn validate(db: &mut PgConnection, work: &Work) -> Result<(String, String, Option<Vec<i32>>), ApiError> {
    let scope = settings::media_type_scope(&work.media_type);
    let Some(scope) = scope.filter(|_| work.season_number.is_none() == (work.media_type == "movie")) else {
        return Err(claim_error(422, "bad_scope", "Movies have no season; seasons need one."));
    };
    if let Some(season) = work.season_number
        && !(0..=MAX_SEASON).contains(&season) {
        return Err(claim_error(422, "bad_scope", format!("Season numbers run from 0 to {MAX_SEASON}.")));
    }
    if !settings::enabled_scopes(&mut *db).await?.iter().any(|s| s == scope) {
        let what = if scope == "movie" { "movies" } else { "seasons" };
        return Err(claim_error(422, "scope_disabled", format!("This group does not claim {what}.")));
    }
    let Some(label) = current_profile(db).await?.label(&work.variant_key) else {
        return Err(claim_error(422, "unknown_variant", "That variant is not claimable."));
    };
    let title: Option<Option<String>> =
        sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
            .bind(&work.media_type)
            .bind(work.tmdb_id)
            .fetch_optional(&mut *db)
            .await?;
    let Some(title) = title.flatten() else {
        return Err(claim_error(404, "not_in_catalog", "That title is not in the catalog."));
    };
    let listed = if work.season_number.is_some() {
        Some(
            sqlx::query_scalar("SELECT season_number FROM catalog_season WHERE series_id = $1 ORDER BY season_number")
                .bind(work.tmdb_id)
                .fetch_all(&mut *db)
                .await?,
        )
    } else {
        None
    };
    Ok((title, label, listed))
}

/// The active claim's owner on this work, and since when.
async fn active_owner(db: &mut PgConnection, work: &Work) -> sqlx::Result<Option<(String, DateTime<Utc>)>> {
    sqlx::query_as(
        "SELECT a.username, c.created_at FROM claim c JOIN app_user a ON a.id = c.member_id \
         WHERE c.state = 'active' AND c.media_type = $1 AND c.tmdb_id = $2 \
           AND c.season_number IS NOT DISTINCT FROM $3 AND c.variant_key = $4",
    )
    .bind(&work.media_type)
    .bind(work.tmdb_id)
    .bind(work.season_number)
    .bind(&work.variant_key)
    .fetch_optional(db)
    .await
}

pub async fn check_work(db: &mut PgConnection, member_id: i64, work: &Work) -> Result<Eligibility, ApiError> {
    let (title, variant_label, listed) = validate(db, work).await?;
    let season_listed = match (&listed, work.season_number) {
        (Some(listed), Some(season)) => listed.contains(&season),
        _ => true,
    };
    let block_reason = blocks::covering(db, &work.media_type, work.tmdb_id, work.season_number).await?.map(|b| b.reason);
    let owner = active_owner(db, work).await?;
    let releases: Vec<(i64, String, DateTime<Utc>)> = sqlx::query_as(&format!(
        "SELECT r.id, r.title_snapshot, r.first_seen_at FROM release r \
         WHERE r.media_type = $1 AND r.tmdb_id = $2 AND r.season_number IS NOT DISTINCT FROM $3 \
           AND r.variant_key = $4 AND {} ORDER BY r.first_seen_at",
        counts_sql("r")
    ))
    .bind(&work.media_type)
    .bind(work.tmdb_id)
    .bind(work.season_number)
    .bind(&work.variant_key)
    .fetch_all(&mut *db)
    .await?;
    let release_rule = settings::get_str(&mut *db, "claims.existing_release_rule").await?;
    let claim_limit = settings::get(&mut *db, "claims.active_limit").await?.as_i64();
    let active_claims: i64 =
        sqlx::query_scalar("SELECT count(*) FROM claim WHERE member_id = $1 AND state = 'active'")
            .bind(member_id)
            .fetch_one(&mut *db)
            .await?;
    Ok(Eligibility {
        title,
        variant_label,
        owner_since: owner.as_ref().map(|o| o.1),
        owner: owner.map(|o| o.0),
        releases: releases
            .into_iter()
            .map(|(id, title, first_seen_at)| ExistingRelease { id, title, first_seen_at })
            .collect(),
        release_rule,
        active_claims,
        claim_limit,
        listed_seasons: listed,
        season_listed,
        block_reason,
    })
}

pub fn clean_notes(notes: Option<&str>) -> Result<Option<String>, ApiError> {
    let Some(notes) = notes.filter(|n| !n.trim().is_empty()) else { return Ok(None) };
    if notes.chars().count() > MAX_NOTES {
        return Err(claim_error(422, "notes_too_long", "Notes have at most 1,000 characters."));
    }
    Ok(Some(notes.trim().to_owned()))
}

/// The public label as one line of plain text; None when nothing is left.
pub fn clean_public_label(label: Option<&str>) -> Result<Option<String>, ApiError> {
    let spaced: String = label.unwrap_or_default().chars().map(|c| if c.is_control() { ' ' } else { c }).collect();
    let label = spaced.split_whitespace().collect::<Vec<_>>().join(" ");
    if label.chars().count() > MAX_PUBLIC_LABEL {
        return Err(claim_error(
            422,
            "public_label_too_long",
            format!("A public label has at most {MAX_PUBLIC_LABEL} characters."),
        ));
    }
    Ok(Some(label).filter(|l| !l.is_empty()))
}

/// The first rule that stops `work`, or a confirmation it still needs.
fn enforce(elig: &Eligibility, work: &Work, confirm: bool, confirm_unlisted: bool) -> Result<(), ApiError> {
    if let Some(err) = elig.blocked_reason() {
        return Err(err);
    }
    if !elig.season_listed && !confirm_unlisted {
        return Err(claim_error(
            409,
            "season_not_listed",
            elig.unlisted_message(work.season_number).unwrap_or_default(),
        )
        .with_field("listed_seasons", json!(elig.listed_seasons)));
    }
    if elig.needs_confirmation() && !confirm {
        return Err(claim_error(409, "confirm_release", "A release of this variant already exists. Claim anyway?")
            .with_field("releases", elig.releases.len()));
    }
    Ok(())
}

/// Another member's claim committed between the check and the write.
async fn taken(db: &mut PgConnection, work: &Work) -> Result<ApiError, ApiError> {
    let owner = active_owner(db, work).await?;
    Ok(claim_error(
        409,
        "taken",
        format!("{} already claimed this.", owner.as_ref().map_or("Someone", |o| o.0.as_str())),
    )
    .with_field("owner", json!(owner.as_ref().map(|o| &o.0)))
    .with_field("owner_since", outbox::iso(owner.as_ref().map(|o| &o.1))))
}

fn is_active_work_violation(err: &sqlx::Error) -> bool {
    matches!(err, sqlx::Error::Database(e) if e.constraint() == Some(ACTIVE_WORK_INDEX))
}

async fn lifetime_days(db: &mut PgConnection) -> sqlx::Result<Option<f64>> {
    Ok(settings::get(db, "claims.lifetime_days").await?.as_f64())
}

/// Expiry for a claim created or renewed now, as a SQL expression on `$days`
/// (NULL days: no expiry).
const NEW_EXPIRY: &str = "now() + make_interval(days => $1)";

pub struct NewClaim<'a> {
    pub confirm: bool,
    pub confirm_unlisted: bool,
    pub notes: Option<&'a str>,
    pub public_label: Option<&'a str>,
}

/// Create a claim. `confirm` accepts an existing release (rule "warn");
/// `confirm_unlisted` accepts a season number TMDB doesn't list.
pub async fn create_claim(db: &mut PgConnection, member: &User, work: &Work, opts: NewClaim<'_>) -> Result<Claim, ApiError> {
    sqlx::query("SELECT pg_advisory_xact_lock_shared($1)").bind(PROFILE_LOCK_ID).execute(&mut *db).await?;
    // Serialises this member's claim attempts so the limit check holds.
    sqlx::query("SELECT id FROM app_user WHERE id = $1 FOR UPDATE").bind(member.id).execute(&mut *db).await?;
    let elig = check_work(db, member.id, work).await?;
    enforce(&elig, work, opts.confirm, opts.confirm_unlisted)?;
    let notes = clean_notes(opts.notes)?;
    let public_label = clean_public_label(opts.public_label)?;
    let version = current_profile(db).await?.version;
    let days = lifetime_days(db).await?.map(|d| d as i32);
    sqlx::query("SAVEPOINT new_claim").execute(&mut *db).await?;
    let inserted: Result<Claim, sqlx::Error> = sqlx::query_as(&format!(
        "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, profile_version, \
         title_snapshot, expires_at, notes, public_label) \
         VALUES ($2, $3, $4, $5, $6, $7, $8, {NEW_EXPIRY}, $9, $10) RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(days)
    .bind(member.id)
    .bind(&work.media_type)
    .bind(work.tmdb_id)
    .bind(work.season_number)
    .bind(&work.variant_key)
    .bind(version)
    .bind(&elig.title)
    .bind(notes)
    .bind(public_label)
    .fetch_one(&mut *db)
    .await;
    let claim = match inserted {
        Ok(claim) => claim,
        Err(e) if is_active_work_violation(&e) => {
            sqlx::query("ROLLBACK TO SAVEPOINT new_claim").execute(&mut *db).await?;
            return Err(taken(db, work).await?);
        }
        Err(e) => return Err(e.into()),
    };
    sqlx::query("RELEASE SAVEPOINT new_claim").execute(&mut *db).await?;
    event(db, &claim, "created", Some(member.id), None).await?;
    Ok(claim)
}

fn scope_label(season_number: Option<i32>, label: &str) -> String {
    match season_number {
        None => label.to_owned(),
        Some(n) => format!("Season {n} · {label}"),
    }
}

/// "The Movie · 1080p" or "The Show · Season 2 · 2160p".
pub async fn describe_claim(db: &mut PgConnection, claim: &Claim) -> sqlx::Result<String> {
    let label = current_profile(db).await?.label_or_key(&claim.variant_key);
    Ok(format!("{} · {}", claim.title_snapshot, scope_label(claim.season_number, &label)))
}

fn when(moment: &DateTime<Utc>) -> String {
    moment.format("%Y-%m-%d %H:%M UTC").to_string()
}

fn with_reason(message: String, reason: Option<&str>) -> String {
    match reason {
        Some(r) if !r.is_empty() => format!("{message} Reason: {r}"),
        _ => message,
    }
}

/// Send the claim's owner a notice, unless the owner made the change.
pub async fn notify_owner(
    db: &mut PgConnection,
    claim: &Claim,
    actor: Option<&User>,
    kind: &str,
    title: &str,
    message: &str,
) -> sqlx::Result<()> {
    if actor.is_some_and(|a| a.id == claim.member_id) {
        return Ok(());
    }
    send_notice(db, claim.member_id, &format!("claims.{kind}"), title, message).await
}

pub async fn locked_claim(db: &mut PgConnection, claim_id: i64) -> Result<Claim, ApiError> {
    sqlx::query_as(&format!("SELECT {CLAIM_COLUMNS} FROM claim WHERE id = $1 FOR UPDATE"))
        .bind(claim_id)
        .fetch_optional(&mut *db)
        .await?
        .ok_or_else(|| claim_error(404, "not_found", "No such claim."))
}

pub fn require_active(claim: &Claim) -> Result<(), ApiError> {
    if claim.state != "active" {
        return Err(claim_error(409, "not_active", format!("This claim is already {}.", claim.state)));
    }
    Ok(())
}

fn clean(reason: Option<&str>) -> Option<String> {
    reason.map(str::trim).filter(|r| !r.is_empty()).map(str::to_owned)
}

/// What an edit changes; `None` keeps the claim's value.
#[derive(Default)]
pub struct ClaimEdit {
    pub season_number: Option<Option<i32>>,
    pub variant_key: Option<String>,
    pub notes: Option<Option<String>>,
    pub public_label: Option<Option<String>>,
    pub confirm: bool,
    pub confirm_unlisted: bool,
}

/// Change a claim's season, variant, public label or notes. The owner may change
/// their own claim; a manager anyone's, except the notes, which only the owner
/// touches. The new unit of work passes the same rules as a new claim, except the
/// active-claim limit. Returns the claim and a description of the change
/// ("2160p → 2160p · DV"), None when only the notes or the owner's own label
/// changed. The claim's history, which every member reads, leaves the label out:
/// a label a manager removed should not live on there.
pub async fn edit_claim(
    db: &mut PgConnection,
    claim_id: i64,
    actor: &User,
    edit: ClaimEdit,
) -> Result<(Claim, Option<String>), ApiError> {
    sqlx::query("SELECT pg_advisory_xact_lock_shared($1)").bind(PROFILE_LOCK_ID).execute(&mut *db).await?;
    let claim = locked_claim(db, claim_id).await?;
    let own = claim.member_id == actor.id;
    if !own && !actor.is_staff() {
        return Err(claim_error(403, "forbidden", "Only the claim's owner or a manager can edit it."));
    }
    if let Some(notes) = &edit.notes {
        if !own {
            return Err(claim_error(403, "forbidden", "Only the claim's owner can edit its notes."));
        }
        let notes = clean_notes(notes.as_deref())?;
        sqlx::query("UPDATE claim SET notes = $2 WHERE id = $1").bind(claim.id).bind(notes).execute(&mut *db).await?;
    }
    let mut label_change = None;
    if let Some(label) = &edit.public_label {
        let label = clean_public_label(label.as_deref())?;
        if label != claim.public_label {
            sqlx::query("UPDATE claim SET public_label = $2 WHERE id = $1")
                .bind(claim.id)
                .bind(&label)
                .execute(&mut *db)
                .await?;
            if !own {
                let shown = |l: &Option<String>| l.as_ref().map_or("none".to_owned(), |l| format!("“{l}”"));
                label_change = Some(format!("public label {} → {}", shown(&claim.public_label), shown(&label)));
            }
        }
    }
    let season = edit.season_number.unwrap_or(claim.season_number);
    let key = edit.variant_key.clone().unwrap_or_else(|| claim.variant_key.clone());
    let mut change = None;
    if (season, key.as_str()) != (claim.season_number, claim.variant_key.as_str()) {
        require_active(&claim)?;
        let work = Work { media_type: claim.media_type.clone(), tmdb_id: claim.tmdb_id, season_number: season, variant_key: key };
        let mut elig = check_work(db, claim.member_id, &work).await?;
        elig.claim_limit = None;
        enforce(&elig, &work, edit.confirm, edit.confirm_unlisted)?;
        let profile = current_profile(db).await?;
        change = Some(format!(
            "{} → {}",
            scope_label(claim.season_number, &profile.label_or_key(&claim.variant_key)),
            scope_label(work.season_number, &elig.variant_label)
        ));
        sqlx::query("SAVEPOINT edit_claim").execute(&mut *db).await?;
        let updated = sqlx::query(
            "UPDATE claim SET season_number = $2, variant_key = $3, profile_version = $4, \
             completion_requested_at = NULL, completion_request_reason = NULL, completion_request_url = NULL \
             WHERE id = $1",
        )
        .bind(claim.id)
        .bind(work.season_number)
        .bind(&work.variant_key)
        .bind(profile.version)
        .execute(&mut *db)
        .await;
        match updated {
            Ok(_) => {
                sqlx::query("RELEASE SAVEPOINT edit_claim").execute(&mut *db).await?;
            }
            Err(e) if is_active_work_violation(&e) => {
                sqlx::query("ROLLBACK TO SAVEPOINT edit_claim").execute(&mut *db).await?;
                return Err(taken(db, &work).await?);
            }
            Err(e) => return Err(e.into()),
        }
    }
    let claim = Claim::by_id(db, claim_id).await?.expect("locked");
    if let Some(change) = &change {
        event(db, &claim, "edited", Some(actor.id), Some(change)).await?;
    }
    let changes: Vec<String> = change.into_iter().chain(label_change).collect();
    let change = (!changes.is_empty()).then(|| changes.join("; "));
    if let Some(change) = &change {
        let message = format!("{} changed your claim on {}: {change}.", actor.username, claim.title_snapshot);
        notify_owner(db, &claim, Some(actor), "edited", "Claim changed", &message).await?;
    }
    Ok((claim, change))
}

/// Remove a claim and its history for good. The owner may delete their own
/// claim unless it is completed; staff someone else's non-completed claim; only
/// Admins a completed claim, which takes its points with it. Consumers hear of
/// an active claim's deletion as a cancellation.
pub async fn delete_claim(db: &mut PgConnection, claim_id: i64, actor: &User) -> Result<Claim, ApiError> {
    let claim = locked_claim(db, claim_id).await?;
    let own = claim.member_id == actor.id;
    if !own && !actor.is_staff() {
        return Err(claim_error(403, "forbidden", "Only the claim's owner or a manager can delete it."));
    }
    if claim.state == "completed" && !actor.is_admin() {
        if actor.is_staff() {
            return Err(claim_error(403, "forbidden", "Only an Admin can delete a completed claim."));
        }
        return Err(claim_error(409, "completed", "A completed claim stays in the history. Ask an Admin to remove it."));
    }
    if claim.state == "active" {
        let mut sections = Map::new();
        sections.insert(
            "cancellation".into(),
            json!({"actor": outbox::username(db, Some(actor.id)).await?, "reason": "Claim deleted."}),
        );
        publish(db, &claim, "claim.canceled", sections).await?;
    }
    let mut message = format!(
        "{} deleted your {} claim on {}.",
        actor.username,
        claim.state,
        describe_claim(db, &claim).await?
    );
    if claim.state == "completed" {
        message.push_str(" Its contribution points were removed with it.");
    }
    notify_owner(db, &claim, Some(actor), "deleted", "Claim deleted", &message).await?;
    sqlx::query("DELETE FROM contribution_entry WHERE claim_id = $1").bind(claim.id).execute(&mut *db).await?;
    sqlx::query("DELETE FROM claim WHERE id = $1").bind(claim.id).execute(&mut *db).await?;
    Ok(claim)
}

pub async fn cancel_claim(db: &mut PgConnection, claim_id: i64, actor: &User, reason: Option<&str>) -> Result<Claim, ApiError> {
    let claim = locked_claim(db, claim_id).await?;
    let own = claim.member_id == actor.id;
    if !own && !actor.is_staff() {
        return Err(claim_error(403, "forbidden", "Only the claim's owner or a manager can cancel it."));
    }
    let reason = clean(reason);
    if !own && reason.is_none() {
        return Err(claim_error(422, "reason_required", "Give a reason when cancelling someone else's claim."));
    }
    require_active(&claim)?;
    let claim: Claim = sqlx::query_as(&format!(
        "UPDATE claim SET state = 'canceled', closed_at = now(), closed_by_id = $2, close_reason = $3, \
         completion_requested_at = NULL, completion_request_reason = NULL, completion_request_url = NULL \
         WHERE id = $1 RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(claim.id)
    .bind(actor.id)
    .bind(&reason)
    .fetch_one(&mut *db)
    .await?;
    event(db, &claim, "canceled", Some(actor.id), reason.as_deref()).await?;
    let message = with_reason(
        format!("{} canceled your claim on {}.", actor.username, describe_claim(db, &claim).await?),
        reason.as_deref(),
    );
    notify_owner(db, &claim, Some(actor), "canceled", "Claim canceled", &message).await?;
    Ok(claim)
}

/// Drop the deadline of every active claim, for a group whose claims stopped
/// expiring. Returns how many claims had one.
pub async fn clear_deadlines(db: &mut PgConnection) -> sqlx::Result<u64> {
    Ok(sqlx::query(
        "UPDATE claim SET expires_at = NULL, reminded_at = NULL WHERE state = 'active' AND expires_at IS NOT NULL",
    )
    .execute(db)
    .await?
    .rows_affected())
}

/// Record a claim transition in its history and, for consumers, in the outbox.
/// `completed` is published by matching, which adds the release.
pub async fn event(
    db: &mut PgConnection,
    claim: &Claim,
    kind: &str,
    actor_id: Option<i64>,
    reason: Option<&str>,
) -> sqlx::Result<()> {
    sqlx::query("INSERT INTO claim_event (claim_id, kind, actor_id, reason, expires_at) VALUES ($1, $2, $3, $4, $5)")
        .bind(claim.id)
        .bind(kind)
        .bind(actor_id)
        .bind(reason)
        .bind(claim.expires_at)
        .execute(&mut *db)
        .await?;
    let actor = outbox::username(db, actor_id).await?;
    let mut sections = Map::new();
    let event_type = match kind {
        "created" => "claim.created",
        "canceled" => {
            sections.insert("cancellation".into(), json!({"actor": actor, "reason": reason}));
            "claim.canceled"
        }
        "renewed" | "extended" => {
            sections.insert("renewal".into(), json!({"mode": kind, "actor": actor, "reason": reason}));
            "claim.renewed"
        }
        _ => return Ok(()),
    };
    publish(db, claim, event_type, sections).await
}

/// The owner restarts the claim's lifetime from now.
pub async fn renew_claim(db: &mut PgConnection, claim_id: i64, actor: &User) -> Result<Claim, ApiError> {
    let claim = locked_claim(db, claim_id).await?;
    if claim.member_id != actor.id {
        return Err(claim_error(403, "forbidden", "Only the claim's owner can renew it."));
    }
    require_active(&claim)?;
    let Some(days) = lifetime_days(db).await? else {
        return Err(claim_error(409, "no_lifetime", "Claims in this group do not expire."));
    };
    let claim: Claim = sqlx::query_as(&format!(
        "UPDATE claim SET renewed_at = now(), expires_at = {NEW_EXPIRY}, reminded_at = NULL \
         WHERE id = $2 RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(days as i32)
    .bind(claim.id)
    .fetch_one(&mut *db)
    .await?;
    event(db, &claim, "renewed", Some(actor.id), None).await?;
    Ok(claim)
}

/// A manager pushes an expiring claim's deadline out, with a reason.
pub async fn extend_claim(
    db: &mut PgConnection,
    claim_id: i64,
    actor: &User,
    days: i64,
    reason: Option<&str>,
) -> Result<Claim, ApiError> {
    if !actor.is_staff() {
        return Err(claim_error(403, "forbidden", "Only a manager can extend a claim."));
    }
    let Some(reason) = clean(reason) else {
        return Err(claim_error(422, "reason_required", "Give a reason for the extension."));
    };
    let claim = locked_claim(db, claim_id).await?;
    require_active(&claim)?;
    if claim.expires_at.is_none() {
        return Err(claim_error(409, "no_expiry", "This claim does not expire."));
    }
    // Extend from the later of the current deadline and now.
    let claim: Claim = sqlx::query_as(&format!(
        "UPDATE claim SET expires_at = greatest(expires_at, now()) + make_interval(days => $2), \
         reminded_at = NULL WHERE id = $1 RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(claim.id)
    .bind(days as i32)
    .fetch_one(&mut *db)
    .await?;
    event(db, &claim, "extended", Some(actor.id), Some(&reason)).await?;
    let message = with_reason(
        format!(
            "{} extended your claim on {} to {}.",
            actor.username,
            describe_claim(db, &claim).await?,
            when(&claim.expires_at.expect("has a deadline"))
        ),
        Some(&reason),
    );
    notify_owner(db, &claim, Some(actor), "extended", "Claim extended", &message).await?;
    Ok(claim)
}

/// Expire active claims past their deadline. Returns their ids. One UPDATE: a
/// concurrent renew or cancel holds the row lock, and PostgreSQL re-checks the
/// WHERE clause after it commits, so a renewed claim is skipped.
pub async fn expire_due_claims(db: &mut PgConnection) -> sqlx::Result<Vec<i64>> {
    let mut claims: Vec<Claim> = sqlx::query_as(&format!(
        "UPDATE claim SET state = 'expired', completion_requested_at = NULL, completion_request_reason = NULL, \
         completion_request_url = NULL, closed_at = now(), closed_by_id = NULL, \
         close_reason = 'Not renewed before its expiry date.' \
         WHERE state = 'active' AND expires_at <= now() RETURNING {CLAIM_COLUMNS}"
    ))
    .fetch_all(&mut *db)
    .await?;
    claims.sort_by_key(|c| c.id);
    let ids: Vec<i64> = claims.iter().map(|c| c.id).collect();
    if ids.is_empty() {
        return Ok(ids);
    }
    sqlx::query(
        "INSERT INTO claim_event (claim_id, kind, expires_at) \
         SELECT id, 'expired', expires_at FROM claim WHERE id = ANY($1)",
    )
    .bind(&ids)
    .execute(&mut *db)
    .await?;
    for claim in &claims {
        publish(db, claim, "claim.expired", Map::new()).await?;
        let message = format!(
            "Your claim on {} expired because it wasn't renewed in time. It is open for anyone to claim again.",
            describe_claim(db, claim).await?
        );
        notify_owner(db, claim, None, "expired", "Claim expired", &message).await?;
    }
    Ok(ids)
}

/// Remind owners of active claims entering the reminder window, once per
/// deadline. A reminder window of 0 days sends none. Returns their ids.
pub async fn remind_expiring_claims(db: &mut PgConnection) -> sqlx::Result<Vec<i64>> {
    let days = settings::get(&mut *db, "claims.reminder_days").await?.as_f64().unwrap_or(0.0);
    if days == 0.0 {
        return Ok(Vec::new());
    }
    let mut claims: Vec<Claim> = sqlx::query_as(&format!(
        "UPDATE claim SET reminded_at = now() \
         WHERE state = 'active' AND reminded_at IS NULL AND expires_at > now() \
           AND expires_at <= now() + make_interval(days => $1) RETURNING {CLAIM_COLUMNS}"
    ))
    .bind(days as i32)
    .fetch_all(&mut *db)
    .await?;
    claims.sort_by_key(|c| c.id);
    for claim in &claims {
        let message = format!(
            "Your claim on {} expires {}. Renew it on My claims to keep it.",
            describe_claim(db, claim).await?,
            when(&claim.expires_at.expect("in the window"))
        );
        notify_owner(db, claim, None, "expiring", "Claim expiring soon", &message).await?;
    }
    Ok(claims.iter().map(|c| c.id).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn seasons_are_described_in_runs() {
        assert_eq!(describe_seasons(&[0, 1, 2, 3, 5]), "TMDB lists seasons 1–3, 5");
        assert_eq!(describe_seasons(&[1]), "TMDB lists season 1");
        assert_eq!(describe_seasons(&[0]), "TMDB lists no seasons for this series");
    }
}
