//! What does one sighting mean? (the Python core's `enc0re.matching.match`)
//!
//! `decide()` only reads. It runs the checks in a fixed order and returns a
//! `Decision`; `apply` records it (release, completion). Checks:
//!
//! 1. group identity   evidence group in `matching.group_tags`
//! 2. media identity   TMDb ID, else IMDb ID through the catalog; disagreement -> review
//! 3. scope            an episode never completes a season; several seasons -> review
//! 4. variant          evidence projected onto the current profile; several fits -> review,
//!    unless one value carries the others ("DV HDR" is Dolby Vision).
//!    Qualifiers must match exactly: none in the name means none
//! 5. release          same title, season and words in the name (`name_words`): the same
//!    release, whatever variant it was read as; the name on another title -> review
//! 6. trust            a review-mode source (not confirmed by a manager) -> review
//! 7. completion       active claim, published after creation + tolerance;
//!    inside the tolerance window around creation -> review
//!
//! An observe-mode source never completes a claim and never asks for review.

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::sync::LazyLock;

use chrono::{DateTime, Duration, Utc};
use regex::Regex;
use serde_json::Value;
use sqlx::PgConnection;

use super::parser::{Evidence, evidence_for, name_words};
use crate::settings;
use crate::variants::{AttributeDef, Profile, carried, parse_key, variant_key};
use crate::web::pyval::py_strip;

/// Every reason code, with the text managers see. Codes are stable (API, events).
pub const REASONS: &[(&str, &str)] = &[
    ("completed", "Completed the active claim."),
    ("no_active_claim", "Recorded the release; nobody had claimed it."),
    ("predates_claim", "Recorded the release; it was published before the claim."),
    ("claim_closed", "Recorded the release; the claim was closed before it could complete."),
    ("observed_only", "Recorded the release; the source only observes, so the claim stays open."),
    ("group_tags_unset", "The group's release tags are not set (Settings → Releases → Release matching)."),
    ("no_group", "The release name has no group tag."),
    ("no_external_ids", "The source sent no TMDb or IMDb ID."),
    ("unknown_title", "The IMDb ID is not in the catalog."),
    ("conflicting_ids", "The TMDb and IMDb IDs point at different titles."),
    ("unknown_scope", "Can't tell whether this is a season pack or an episode."),
    ("scope_conflict", "The scope doesn't fit the title's media type."),
    ("multi_season", "The release covers several seasons."),
    ("missing_evidence", "The release doesn't say which variant it is."),
    ("ambiguous_variant", "Several claimable variants fit this release."),
    ("stale_resolution", "A manager resolved this release to a value the variant profile no longer has."),
    ("release_conflict", "A release with this name was already matched to other work."),
    ("tolerance_window", "Published too close to the claim's creation to be sure."),
    ("untrusted_source", "Seen on a source in review mode. Confirm it to record the release."),
    ("error", "Matching failed repeatedly; see the error."),
    ("not_our_group", "Released by another group."),
    ("episode", "A single episode never completes a season."),
    ("scope_disabled", "The group doesn't claim this scope."),
    ("variant_not_claimable", "Not a claimable variant."),
    ("withdrawn", "The source withdrew this item before it was matched."),
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Unit {
    pub media_type: String,
    pub tmdb_id: i64,
    pub season_number: Option<i32>,
    pub variant_key: String,
}

/// What matching needs from a sighting and its source.
#[derive(Clone, Debug)]
pub struct Facts {
    /// The sighting being matched; None for a name that isn't stored.
    pub sighting_id: Option<i64>,
    pub raw_name: String,
    pub published_at: DateTime<Utc>,
    pub evidence: Value,
    pub external_ids: Value,
    /// trusted, review or observe; a confirmed sighting is matched as trusted.
    pub mode: String,
    /// A manager's resolution in review: wins over the parser, the adapter and
    /// the external IDs. Keys, each optional: "attributes", "title", "season".
    pub resolved: Option<Value>,
}

#[derive(Clone, Debug)]
pub struct Decision {
    /// matched, unresolved or ignored.
    pub status: &'static str,
    pub reason: &'static str,
    pub evidence: Evidence,
    pub detail: Option<String>,
    pub unit: Option<Unit>,
    pub title: Option<String>,
    pub name_key: Option<String>,
    /// The existing release with this name.
    pub release_id: Option<i64>,
    /// The existing release was matched to other work and nothing holds it
    /// there: recording moves it to `unit`.
    pub move_release: bool,
    /// The claim to complete (or the one a review item is about).
    pub claim_id: Option<i64>,
}

impl Decision {
    fn new(status: &'static str, reason: &'static str, evidence: &Evidence) -> Self {
        Self {
            status,
            reason,
            evidence: evidence.clone(),
            detail: None,
            unit: None,
            title: None,
            name_key: None,
            release_id: None,
            move_release: false,
            claim_id: None,
        }
    }

    fn detail(mut self, detail: String) -> Self {
        self.detail = Some(detail);
        self
    }

    pub fn complete(&self) -> bool {
        self.reason == "completed"
    }
}

// ---------------------------------------------------------------- helpers

static EXTENSION: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\.(mkv|mp4|avi|m2ts|ts|iso|nzb|torrent)$").unwrap());
static TRAILING_TAG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s*\[[^\]]*\]\s*$").unwrap());
static SEPARATORS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[\s._]+").unwrap());

/// Normalized release name: how sightings from different sources find one release.
pub fn name_key(raw_name: &str) -> String {
    let mut name = EXTENSION.replace(py_strip(raw_name), "").into_owned();
    while TRAILING_TAG.is_match(&name) {
        name = TRAILING_TAG.replace(&name, "").into_owned();
    }
    SEPARATORS.replace_all(&name, ".").trim_matches('.').to_lowercase()
}

pub async fn group_tags(db: &mut PgConnection) -> sqlx::Result<HashSet<String>> {
    let value = settings::get(&mut *db, "matching.group_tags").await?;
    Ok(value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(|t| py_strip(t).to_lowercase())
        .filter(|t| !t.is_empty())
        .collect())
}

pub async fn tolerance(db: &mut PgConnection) -> sqlx::Result<Duration> {
    let value = settings::get(&mut *db, "matching.tolerance_hours").await?;
    let hours = value.as_f64().or_else(|| value.as_str().and_then(|s| s.trim().parse().ok())).unwrap_or(0.0);
    Ok(Duration::microseconds((hours * 3_600_000_000.0).round() as i64))
}

/// Several values, and one that carries all the others: that one. "DV HDR" is
/// Dolby Vision (which carries HDR10); "DV HDR10+" is the profile's value that
/// carries both, when it has exactly one. Otherwise the values unchanged.
fn covering_value(attr: &AttributeDef, values: BTreeSet<String>) -> BTreeSet<String> {
    if values.len() < 2 {
        return values;
    }
    let carries = carried(&attr.values).unwrap_or_default();
    let covers = |key: &str| values.iter().all(|v| v == key || carries.get(key).is_some_and(|set| set.contains(v)));
    if let Some(named) = values.iter().find(|v| covers(v)) {
        return BTreeSet::from([named.clone()]);
    }
    let mut above = attr.values.iter().filter(|v| covers(&v.key));
    match (above.next(), above.next()) {
        (Some(only), None) => BTreeSet::from([only.key.clone()]),
        _ => values,
    }
}

#[derive(Debug, PartialEq)]
pub enum Projection {
    /// Exactly one key.
    Ok(String),
    /// Up to 64 examples.
    Ambiguous(Vec<String>),
    None,
    /// The label of the attribute the evidence lacks.
    Missing(String),
}

/// Fit evidence onto the profile.
pub fn project_evidence(profile: &Profile, evidence: &Evidence) -> Projection {
    let mut choices: BTreeMap<&str, BTreeSet<String>> = BTreeMap::new();
    for attr in &profile.definition.attributes {
        let values: BTreeSet<String> = match evidence.attributes.get(&attr.key) {
            Some(v) if !v.is_empty() => v.iter().cloned().collect(),
            _ => match &attr.default {
                Some(d) => BTreeSet::from([d.clone()]),
                None => return Projection::Missing(attr.label.clone()),
            },
        };
        choices.insert(&attr.key, covering_value(attr, values));
    }
    let mut fits: Vec<String> = profile
        .variants
        .iter()
        .filter(|v| v.assignment.iter().all(|(k, val)| choices.get(k.as_str()).is_some_and(|c| c.contains(val))))
        .map(|v| v.key.clone())
        .collect();
    fits.sort();
    if fits.is_empty() {
        return Projection::None;
    }
    // Qualifiers: no value means none; a value the profile lacks fits nothing.
    let mut extra: Vec<Vec<(String, String)>> = Vec::new();
    for q in &profile.definition.qualifiers {
        let Some(values) = evidence.attributes.get(&q.key).filter(|v| !v.is_empty()) else { continue };
        if values.iter().any(|v| !q.values.iter().any(|known| known.key == *v)) {
            return Projection::None;
        }
        let unique: BTreeSet<&String> = values.iter().collect();
        extra.push(unique.into_iter().map(|v| (q.key.clone(), v.clone())).collect());
    }
    if !extra.is_empty() {
        let mut combined = Vec::new();
        'outer: for base in &fits {
            for combo in product(&extra) {
                if combined.len() == 64 {
                    break 'outer;
                }
                let mut assignment = parse_key(base).unwrap_or_default();
                for (k, v) in combo {
                    assignment.insert(k.clone(), v.clone());
                }
                combined.push(variant_key(&assignment));
            }
        }
        combined.sort();
        fits = combined;
    }
    if fits.len() == 1 { Projection::Ok(fits.remove(0)) } else { Projection::Ambiguous(fits) }
}

/// `itertools.product`, in its order.
fn product<T>(lists: &[Vec<T>]) -> Vec<Vec<&T>> {
    let mut out: Vec<Vec<&T>> = vec![Vec::new()];
    for list in lists {
        out = out.into_iter().flat_map(|prefix| list.iter().map(move |item| {
            let mut next = prefix.clone();
            next.push(item);
            next
        })).collect();
    }
    out
}

/// (error reason, media_type, tmdb_id).
pub async fn identity(db: &mut PgConnection, ids: &Value) -> sqlx::Result<Result<(String, i64), &'static str>> {
    let tmdb = ids.get("tmdb").filter(|t| truthy(t));
    let imdb = ids.get("imdb").and_then(Value::as_str).filter(|s| !s.is_empty());
    let mut by_imdb: Vec<(String, i64)> = Vec::new();
    if let Some(imdb) = imdb {
        by_imdb = sqlx::query_as(
            "SELECT media_type, tmdb_id FROM catalog_title WHERE imdb_id = $1 ORDER BY media_type, tmdb_id",
        )
        .bind(imdb)
        .fetch_all(&mut *db)
        .await?;
    }
    if let Some(tmdb) = tmdb {
        let media_type = tmdb["media_type"].as_str().unwrap_or_default().to_owned();
        let tmdb_id = tmdb["id"].as_i64().unwrap_or_default();
        if !by_imdb.is_empty() && !by_imdb.iter().any(|(m, t)| *m == media_type && *t == tmdb_id) {
            return Ok(Err("conflicting_ids"));
        }
        return Ok(Ok((media_type, tmdb_id)));
    }
    if imdb.is_some() {
        return Ok(match by_imdb.len() {
            0 => Err("unknown_title"),
            1 => Ok(by_imdb.remove(0)),
            _ => Err("conflicting_ids"),
        });
    }
    Ok(Err("no_external_ids"))
}

fn truthy(value: &Value) -> bool {
    settings::truthy(value)
}

pub async fn titles(db: &mut PgConnection, media_type: &str, tmdb_id: i64) -> sqlx::Result<Vec<String>> {
    let row: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT title, original_title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2",
    )
    .bind(media_type)
    .bind(tmdb_id)
    .fetch_optional(db)
    .await?;
    Ok(row.map(|(t, o)| [Some(t), o].into_iter().flatten().filter(|s| !s.is_empty()).collect()).unwrap_or_default())
}

/// Whether a release must stay on its work: a claim was completed with it, or
/// a sighting that isn't waiting for matching holds it. Observe-mode
/// sightings don't hold a release against a trusted or review source.
async fn release_settled(db: &mut PgConnection, release_id: i64, mode: &str) -> sqlx::Result<bool> {
    let completed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM claim WHERE completed_release_id = $1)")
        .bind(release_id)
        .fetch_one(&mut *db)
        .await?;
    if completed {
        return Ok(true);
    }
    let observe_filter = if mode == "observe" {
        ""
    } else {
        " AND NOT EXISTS (SELECT 1 FROM release_source rs WHERE rs.id = s.source_id \
           AND rs.mode = 'observe' AND s.confirmed_at IS NULL)"
    };
    sqlx::query_scalar(&format!(
        "SELECT EXISTS (SELECT s.id FROM sighting s WHERE s.release_id = $1 \
         AND s.match_status <> 'pending'{observe_filter})"
    ))
    .bind(release_id)
    .fetch_one(db)
    .await
}

/// The evidence for a name, read with the profile's spellings.
pub fn read_name(profile: &Profile, raw_name: &str, adapter: Option<&Value>, titles: &[String]) -> Evidence {
    let d = &profile.definition;
    evidence_for(raw_name, adapter, &d.qualifiers, titles, &d.attributes)
}

/// Evidence with a manager's resolution applied.
pub fn resolve(evidence: Evidence, resolved: Option<&Value>) -> Evidence {
    let Some(resolved) = resolved.filter(|r| truthy(r)) else { return evidence };
    let mut out = evidence;
    if let Some(attrs) = resolved.get("attributes").and_then(Value::as_object) {
        for (key, value) in attrs {
            match value {
                Value::Null => out.attributes.remove(key),
                other => out.attributes.set(key, vec![other.as_str().map_or_else(|| other.to_string(), str::to_owned)]),
            }
        }
    }
    let title = resolved.get("title").filter(|t| truthy(t));
    if title.is_some_and(|t| t["media_type"] == "movie") {
        out.scope = Some("movie".into());
        out.season = None;
        out.episode = None;
    } else if let Some(season) = resolved.get("season").and_then(Value::as_i64) {
        out.scope = Some("season".into());
        out.season = Some(season);
        out.episode = None;
    }
    out
}

/// The first resolved value the profile no longer has, as "Label: value".
pub fn stale_resolution(profile: &Profile, resolved: Option<&Value>) -> Option<String> {
    let attrs = resolved?.get("attributes")?.as_object()?;
    let d = &profile.definition;
    for (key, value) in attrs {
        let text = value.as_str().map_or_else(|| py_value(value), str::to_owned);
        let owner = d
            .attributes
            .iter()
            .map(|a| (&a.key, &a.label, &a.values))
            .chain(d.qualifiers.iter().map(|q| (&q.key, &q.label, &q.values)))
            .find(|(k, _, _)| *k == key);
        match owner {
            None => return Some(format!("{key}: {text}")),
            Some((_, label, values)) => {
                if !value.is_null() && !values.iter().any(|v| Some(v.key.as_str()) == value.as_str()) {
                    return Some(format!("{label}: {text}"));
                }
            }
        }
    }
    None
}

/// Python's `str()` of a JSON value, for messages.
fn py_value(value: &Value) -> String {
    match value {
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

/// 1 when variant `a` carries `b` (a DV file is also HDR10), -1 when `b`
/// carries `a`, 0 when they differ otherwise or are the same.
fn layer_order(profile: &Profile, a: &str, b: &str) -> i32 {
    let (Some(pa), Some(pb)) = (parse_key(a), parse_key(b)) else { return 0 };
    if a == b || !pa.keys().eq(pb.keys()) {
        return 0;
    }
    let mut order = BTreeSet::new();
    for (key, va) in &pa {
        let vb = &pb[key];
        if va == vb {
            continue;
        }
        let Some(attr) = profile.definition.attributes.iter().find(|x| &x.key == key) else {
            return 0; // qualifiers are never layered
        };
        let layers = carried(&attr.values).unwrap_or_default();
        if layers.get(va).is_some_and(|s| s.contains(vb)) {
            order.insert(1);
        } else if layers.get(vb).is_some_and(|s| s.contains(va)) {
            order.insert(-1);
        } else {
            return 0;
        }
    }
    if order.len() == 1 { order.into_iter().next().unwrap_or(0) } else { 0 }
}

#[derive(sqlx::FromRow)]
struct ExistingRelease {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
    name: Option<String>,
    /// A claim was completed with it.
    completed: bool,
    /// Names its other matched sightings have now (a tracker can rename an item).
    names: Vec<String>,
}

impl ExistingRelease {
    fn same_work(&self, unit: &Unit) -> bool {
        self.media_type == unit.media_type && self.tmdb_id == unit.tmdb_id && self.season_number == unit.season_number
    }

    fn unit(&self) -> Unit {
        Unit {
            media_type: self.media_type.clone(),
            tmdb_id: self.tmdb_id,
            season_number: self.season_number,
            variant_key: self.variant_key.clone(),
        }
    }
}

const SAME_SEASON: &str = "season_number IS NOT DISTINCT FROM $3";

const EXISTING: &str = "SELECT r.id, r.media_type, r.tmdb_id, r.season_number, r.variant_key, r.name, \
     EXISTS (SELECT 1 FROM claim c WHERE c.completed_release_id = r.id) AS completed, \
     ARRAY(SELECT s.raw_name::text FROM sighting s WHERE s.release_id = r.id \
           AND s.match_status <> 'pending' AND s.id IS DISTINCT FROM $1) AS names \
     FROM release r";

/// The release this name belongs to. First one of the same title and season
/// whose name, or one of its sightings' names, has the same words (one that
/// completed a claim, else the oldest), whatever its variant. Otherwise the one
/// with exactly this name, which then belongs to other work.
async fn find_release(db: &mut PgConnection, facts: &Facts, unit: &Unit, nkey: &str) -> sqlx::Result<Option<ExistingRelease>> {
    // One sighting of a title and season at a time, so two workers can't both
    // find nothing and record the release twice. Held until the transaction ends.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended(concat_ws('|', 'release', $1::text, $2::bigint, $3::int), 0))")
        .bind(&unit.media_type)
        .bind(unit.tmdb_id)
        .bind(unit.season_number)
        .execute(&mut *db)
        .await?;
    let words = name_words(&facts.raw_name);
    let same = sqlx::query_as::<_, ExistingRelease>(&format!(
        "{EXISTING} WHERE r.media_type = $2 AND r.tmdb_id = $3 AND coalesce(r.season_number, -1) = coalesce($4, -1) \
         ORDER BY completed DESC, r.id"
    ))
    .bind(facts.sighting_id)
    .bind(&unit.media_type)
    .bind(unit.tmdb_id)
    .bind(unit.season_number)
    .fetch_all(&mut *db)
    .await?
    .into_iter()
    .find(|r| r.name.iter().chain(&r.names).any(|n| name_words(n) == words));
    let exact: Option<ExistingRelease> = sqlx::query_as(&format!("{EXISTING} WHERE r.name_key = $2"))
        .bind(facts.sighting_id)
        .bind(nkey)
        .fetch_optional(&mut *db)
        .await?;
    // This very name is settled on another title or season: that needs a manager.
    if let Some(e) = &exact
        && !e.same_work(unit) && release_settled(db, e.id, &facts.mode).await? {
        return Ok(exact);
    }
    Ok(same.or(exact))
}

/// A manager said which variant another sighting of this release is.
async fn variant_set_by_manager(db: &mut PgConnection, release_id: i64, except: Option<i64>) -> sqlx::Result<bool> {
    sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM sighting WHERE release_id = $1 AND id IS DISTINCT FROM $2 \
         AND resolved_evidence->'attributes' IS NOT NULL)",
    )
    .bind(release_id)
    .bind(except)
    .fetch_one(db)
    .await
}

/// "x264 - GRP": the group after a spaced hyphen, only when it is one of ours,
/// because a title can end the same way.
fn spaced_group(raw_name: &str, tags: &HashSet<String>) -> Option<String> {
    let (_, last) = raw_name.rsplit_once(" - ")?;
    let last = last.trim();
    tags.contains(&last.to_lowercase()).then(|| last.to_owned())
}

// ---------------------------------------------------------------- decide

pub async fn decide(db: &mut PgConnection, facts: &Facts, profile: &Profile) -> sqlx::Result<Decision> {
    let mut decision = decide_inner(db, facts, profile).await?;
    if facts.mode == "observe" && decision.status == "unresolved" {
        // An observe-only source never fills the review queue.
        decision.status = "ignored";
        decision.claim_id = None;
    }
    Ok(decision)
}

async fn decide_inner(db: &mut PgConnection, facts: &Facts, profile: &Profile) -> sqlx::Result<Decision> {
    let resolved = facts.resolved.as_ref();
    let adapter = Some(&facts.evidence);
    let mut evidence = resolve(read_name(profile, &facts.raw_name, adapter, &[]), resolved);

    // 1. group identity
    let tags = group_tags(db).await?;
    if tags.is_empty() {
        return Ok(Decision::new("unresolved", "group_tags_unset", &evidence));
    }
    if evidence.group.as_ref().is_none_or(String::is_empty) {
        evidence.group = spaced_group(&facts.raw_name, &tags);
    }
    let Some(group) = evidence.group.clone().filter(|g| !g.is_empty()) else {
        let status = if settings::get_str(&mut *db, "matching.untagged").await? == "ignore" { "ignored" } else { "unresolved" };
        return Ok(Decision::new(status, "no_group", &evidence));
    };
    if !tags.contains(&group.to_lowercase()) {
        return Ok(Decision::new("ignored", "not_our_group", &evidence).detail(format!("Group: {group}.")));
    }

    // 2. media identity
    let title = resolved.and_then(|r| r.get("title")).filter(|t| truthy(t));
    let (media_type, tmdb_id) = match title {
        Some(t) => (
            t["media_type"].as_str().unwrap_or_default().to_owned(),
            t["tmdb_id"].as_i64().or_else(|| t["tmdb_id"].as_str().and_then(|s| s.trim().parse().ok())).unwrap_or_default(),
        ),
        None => match identity(db, &facts.external_ids).await? {
            Ok(found) => found,
            Err(problem) => return Ok(Decision::new("unresolved", problem, &evidence)),
        },
    };

    // Read the name again without its title, now that the catalog knows it:
    // words in a title ("Uncut", "Season") are not tags.
    let names = titles(db, &media_type, tmdb_id).await?;
    if !names.is_empty() {
        evidence = resolve(read_name(profile, &facts.raw_name, adapter, &names), resolved);
        evidence.group = Some(group);
    }

    // 3. scope
    let season = if media_type == "movie" {
        if let Some(scope) = evidence.scope.as_deref().filter(|s| *s != "movie") {
            let detail = format!("A movie, but the name says {scope}.");
            return Ok(Decision::new("unresolved", "scope_conflict", &evidence).detail(detail));
        }
        None
    } else {
        match evidence.scope.as_deref() {
            Some("episode") => return Ok(Decision::new("ignored", "episode", &evidence)),
            Some("multi_season") => return Ok(Decision::new("unresolved", "multi_season", &evidence)),
            Some("movie") => {
                return Ok(Decision::new("unresolved", "scope_conflict", &evidence)
                    .detail("A series, but the source says movie.".into()));
            }
            _ => {}
        }
        match (evidence.scope.as_ref(), evidence.season) {
            (Some(_), Some(season)) => Some(season as i32),
            _ => return Ok(Decision::new("unresolved", "unknown_scope", &evidence)),
        }
    };
    let scopes = settings::enabled_scopes(&mut *db).await?;
    if !settings::media_type_scope(&media_type).is_some_and(|s| scopes.iter().any(|e| e == s)) {
        return Ok(Decision::new("ignored", "scope_disabled", &evidence));
    }

    // 4. variant
    if let Some(stale) = stale_resolution(profile, resolved) {
        let detail = format!("No longer in the profile: {stale}.");
        return Ok(Decision::new("unresolved", "stale_resolution", &evidence).detail(detail));
    }
    let key = match project_evidence(profile, &evidence) {
        Projection::Ok(key) => key,
        Projection::Missing(label) => {
            return Ok(Decision::new("unresolved", "missing_evidence", &evidence).detail(format!("Missing: {label}.")));
        }
        Projection::None => return Ok(Decision::new("ignored", "variant_not_claimable", &evidence)),
        Projection::Ambiguous(keys) => {
            let labels: Vec<String> = keys.iter().map(|k| profile.label_or_key(k)).collect();
            let detail = format!("Could be: {}.", labels.join(", "));
            return Ok(Decision::new("unresolved", "ambiguous_variant", &evidence).detail(detail));
        }
    };
    let mut unit = Unit { media_type: media_type.clone(), tmdb_id, season_number: season, variant_key: key };

    // 5. release identity
    let nkey = name_key(&facts.raw_name);
    let existing = find_release(db, facts, &unit, &nkey).await?;
    let by_manager = resolved.and_then(|r| r.get("attributes")).is_some_and(truthy);
    let mut move_release = false;
    if let Some(e) = existing.as_ref().filter(|e| e.unit() != unit) {
        let settled = release_settled(db, e.id, &facts.mode).await?;
        if !e.same_work(&unit) {
            if settled {
                let mut d = Decision::new("unresolved", "release_conflict", &evidence);
                d.unit = Some(unit);
                d.name_key = Some(nkey);
                return Ok(d);
            }
            move_release = true;
        } else {
            // The same release read as another variant.
            let manager_set = variant_set_by_manager(db, e.id, facts.sighting_id).await?;
            if by_manager {
                if e.completed || manager_set {
                    let mut d = Decision::new("unresolved", "release_conflict", &evidence);
                    d.unit = Some(unit);
                    d.name_key = Some(nkey);
                    return Ok(d);
                }
                move_release = true;
            } else {
                // A more specific reading moves the release up; otherwise a
                // settled release keeps its variant and this sighting joins it.
                let order = layer_order(profile, &unit.variant_key, &e.variant_key);
                let keeps = manager_set || order == -1 || (order == 0 && settled && profile.claimable(&e.variant_key));
                if e.completed || keeps {
                    unit.variant_key = e.variant_key.clone();
                } else {
                    move_release = true;
                }
            }
        }
    }

    let claim: Option<(i64, DateTime<Utc>, String)> = sqlx::query_as(&format!(
        "SELECT id, created_at, title_snapshot FROM claim WHERE state = 'active' AND media_type = $1 \
         AND tmdb_id = $2 AND {SAME_SEASON} AND variant_key = $4 LIMIT 1"
    ))
    .bind(&unit.media_type)
    .bind(unit.tmdb_id)
    .bind(unit.season_number)
    .bind(&unit.variant_key)
    .fetch_optional(&mut *db)
    .await?;
    let catalog_title: Option<String> =
        sqlx::query_scalar("SELECT title FROM catalog_title WHERE media_type = $1 AND tmdb_id = $2")
            .bind(&media_type)
            .bind(tmdb_id)
            .fetch_optional(&mut *db)
            .await?;
    let found = |status: &'static str, reason: &'static str, claim_id: Option<i64>| Decision {
        unit: Some(unit.clone()),
        title: catalog_title.clone().filter(|t| !t.is_empty()).or_else(|| claim.as_ref().map(|c| c.2.clone())),
        name_key: Some(nkey.clone()),
        release_id: existing.as_ref().map(|e| e.id),
        move_release,
        claim_id,
        ..Decision::new(status, reason, &evidence)
    };

    // 6. trust
    if facts.mode == "review" {
        return Ok(found("unresolved", "untrusted_source", claim.as_ref().map(|c| c.0)));
    }

    // 7. completion
    let Some((claim_id, created_at, _)) = &claim else {
        return Ok(found("matched", "no_active_claim", None));
    };
    let window = tolerance(db).await?;
    if facts.published_at < *created_at - window {
        return Ok(found("matched", "predates_claim", None));
    }
    if facts.mode == "observe" {
        return Ok(found("matched", "observed_only", Some(*claim_id)));
    }
    if facts.published_at <= *created_at + window {
        return Ok(found("unresolved", "tolerance_window", Some(*claim_id)));
    }
    Ok(found("matched", "completed", Some(*claim_id)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn name_keys() {
        assert_eq!(name_key("  The.Movie.2020.1080p-GRP.mkv "), "the.movie.2020.1080p-grp");
        assert_eq!(name_key("The Movie 2020 [rartv] [x]"), "the.movie.2020");
        assert_eq!(name_key("_A__b. c_"), "a.b.c");
        assert_eq!(name_key("Name.MKV"), "name");
    }

    #[test]
    fn products_in_order() {
        let lists = vec![vec![1, 2], vec![3, 4]];
        let got: Vec<Vec<i32>> = product(&lists).into_iter().map(|v| v.into_iter().copied().collect()).collect();
        assert_eq!(got, vec![vec![1, 3], vec![1, 4], vec![2, 3], vec![2, 4]]);
    }
}
