//! Bring members and contribution history over from another site (CSV): the
//! Python core's `enc0re.imports`, read by `enc0re import-members` and
//! `enc0re import-contribution`.
//!
//! Each file is checked whole first: one bad row and nothing is written, with
//! every problem listed by line. Rows already imported are skipped, so a file
//! can be run again after fixing it.

use std::collections::{HashMap, HashSet};

use chrono::{DateTime, Datelike, NaiveDate, NaiveTime, Utc, Weekday};
use rust_decimal::Decimal;
use serde_json::{Map, json};
use sqlx::PgConnection;

use crate::activity::{self, Target};
use crate::auth::access::lock_member_access;
use crate::auth::passwords::hash_password;
use crate::auth::token_urlsafe;
use crate::web::pyval::py_repr;
use crate::models::{valid_email, valid_username};
use crate::web::pyval::py_strip;

pub const MAX_IMPORT_POINTS: u32 = 100_000;
pub const MAX_REASON: usize = 500;
const IMPORT_ROLES: &[&str] = &["member", "manager"];

/// Why a file can't be imported.
#[derive(Debug, PartialEq)]
pub enum ImportFailure {
    /// Each problem, by line (Python's `ImportProblems`).
    Problems(Vec<String>),
    /// A row with more values than the header has columns: the Python core
    /// stops there with a traceback (a list value has no `strip`).
    Malformed(String),
}

fn problems<T>(list: Vec<String>) -> Result<T, ImportFailure> {
    Err(ImportFailure::Problems(list))
}

// ---------------------------------------------------------------- CSV

/// Records of Python's `csv.reader` (excel dialect, not strict) over text read
/// with universal newlines: (`line_num` after the record, fields). A blank line
/// is an empty record.
fn csv_records(text: &str) -> Vec<(usize, Vec<String>)> {
    #[derive(PartialEq)]
    enum State {
        StartRecord,
        StartField,
        InField,
        InQuoted,
        QuoteInQuoted,
        EatNewline,
    }
    let text = text.replace("\r\n", "\n").replace('\r', "\n");
    let mut records = Vec::new();
    let mut fields: Vec<String> = Vec::new();
    let mut field = String::new();
    let mut state = State::StartRecord;
    let mut line_num = 0;
    // None is the end of a line (the C reader's EOL).
    for line in text.split_inclusive('\n') {
        line_num += 1;
        for c in line.chars().map(Some).chain([None]) {
            let newline = matches!(c, Some('\n') | None);
            let after = if c.is_none() { State::StartRecord } else { State::EatNewline };
            match state {
                State::StartRecord if c.is_none() => {}
                State::StartRecord if newline => state = State::EatNewline,
                State::StartRecord | State::StartField => {
                    if newline {
                        fields.push(std::mem::take(&mut field));
                        state = after;
                    } else if c == Some('"') {
                        state = State::InQuoted;
                    } else if c == Some(',') {
                        fields.push(std::mem::take(&mut field));
                        state = State::StartField;
                    } else {
                        field.extend(c);
                        state = State::InField;
                    }
                }
                State::InField => {
                    if newline {
                        fields.push(std::mem::take(&mut field));
                        state = after;
                    } else if c == Some(',') {
                        fields.push(std::mem::take(&mut field));
                        state = State::StartField;
                    } else {
                        field.extend(c);
                    }
                }
                State::InQuoted => match c {
                    None => {}
                    Some('"') => state = State::QuoteInQuoted,
                    Some(c) => field.push(c),
                },
                State::QuoteInQuoted => {
                    if c == Some('"') {
                        field.push('"');
                        state = State::InQuoted;
                    } else if c == Some(',') {
                        fields.push(std::mem::take(&mut field));
                        state = State::StartField;
                    } else if newline {
                        fields.push(std::mem::take(&mut field));
                        state = after;
                    } else {
                        field.extend(c);
                        state = State::InField;
                    }
                }
                State::EatNewline => {
                    if c.is_none() {
                        state = State::StartRecord;
                    }
                }
            }
        }
        if state == State::StartRecord {
            records.push((line_num, std::mem::take(&mut fields)));
        }
    }
    // The input ended inside a quoted field: the field so far ends the record.
    if state == State::InQuoted {
        fields.push(field);
        records.push((line_num, fields));
    }
    records
}

/// `_rows`: the header (stripped) is checked, then each row that has a value
/// comes as (line, stripped column -> stripped value), as `csv.DictReader`
/// gives it.
/// (line, stripped column -> stripped value).
type Row = (usize, HashMap<String, String>);

fn rows(text: &str, required: &[&str], allowed: &[&str]) -> Result<Vec<Row>, ImportFailure> {
    let text = text.trim_start_matches('\u{feff}');
    let mut records = csv_records(text).into_iter();
    let fieldnames = records.next().map(|(_, f)| f).unwrap_or_default();
    let header: HashSet<&str> = fieldnames.iter().map(|h| py_strip(h)).collect();
    let mut missing: Vec<&str> = required.iter().copied().filter(|c| !header.contains(c)).collect();
    if !missing.is_empty() {
        missing.sort_unstable();
        return problems(vec![format!("header: missing column(s) {}", missing.join(", "))]);
    }
    let mut unknown: Vec<&str> = header.iter().copied().filter(|h| !allowed.contains(h)).collect();
    if !unknown.is_empty() {
        unknown.sort_unstable();
        return problems(vec![format!("header: unknown column(s) {}", unknown.join(", "))]);
    }
    let mut out = Vec::new();
    for (line, row) in records {
        if row.is_empty() {
            continue; // a blank line
        }
        if row.len() > fieldnames.len() {
            return Err(ImportFailure::Malformed(format!(
                "line {line}: {} values for {} columns",
                row.len(),
                fieldnames.len()
            )));
        }
        // dict(zip(fieldnames, row)), then restval (None) for the columns the row lacks.
        let mut dict: Vec<(&str, String)> = Vec::new();
        for (i, name) in fieldnames.iter().enumerate() {
            let value = row.get(i).cloned().unwrap_or_default();
            match dict.iter_mut().find(|(k, _)| *k == name.as_str()) {
                Some(entry) => entry.1 = value,
                None => dict.push((name.as_str(), value)),
            }
        }
        let mut values = HashMap::new();
        for (k, v) in dict {
            values.insert(py_strip(k).to_owned(), py_strip(&v).to_owned());
        }
        if values.values().any(|v| !v.is_empty()) {
            out.push((line, values));
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------- times

/// `_find_isoformat_datetime_separator`: where the date part ends.
fn iso_separator(s: &[char]) -> Option<usize> {
    let len = s.len();
    if len == 7 {
        return Some(7);
    }
    let digit = |i: usize| s.get(i).is_some_and(char::is_ascii_digit);
    if s[4] == '-' {
        if s[5] == 'W' {
            if len > 8 && s[8] == '-' {
                if len == 9 {
                    return None;
                }
                return Some(if len > 10 && digit(10) { 8 } else { 10 });
            }
            return Some(8);
        }
        return Some(10);
    }
    if s[4] == 'W' {
        let mut idx = 7;
        while idx < len && digit(idx) {
            idx += 1;
        }
        if idx < 9 {
            return Some(idx);
        }
        return Some(if idx % 2 == 0 { 7 } else { 8 });
    }
    Some(8)
}

fn component(s: &[char], from: usize, n: usize) -> Option<u32> {
    let part = s.get(from..from + n)?;
    if !part.iter().all(char::is_ascii_digit) {
        return None;
    }
    part.iter().collect::<String>().parse().ok()
}

/// `_parse_isoformat_date`: YYYY-MM-DD, YYYYMMDD, YYYY-Www[-D], YYYYWww[D].
fn iso_date(s: &[char]) -> Option<NaiveDate> {
    if !matches!(s.len(), 7 | 8 | 10) || !s.iter().all(char::is_ascii) {
        return None;
    }
    let year = component(s, 0, 4)? as i32;
    let has_sep = s[4] == '-';
    let mut pos = 4 + has_sep as usize;
    if s.get(pos) == Some(&'W') {
        pos += 1;
        let week = component(s, pos, 2)?;
        pos += 2;
        let mut day = 1;
        if s.len() > pos {
            if (s[pos] == '-') != has_sep {
                return None;
            }
            pos += has_sep as usize;
            day = component(s, pos, 1)?;
        }
        if !(1..=9999).contains(&year) || !(1..=7).contains(&day) {
            return None;
        }
        let weekday = Weekday::try_from(day as u8 - 1).ok()?;
        let date = NaiveDate::from_isoywd_opt(year, week, weekday)?;
        return (1..=9999).contains(&date.year()).then_some(date);
    }
    let month = component(s, pos, 2)?;
    pos += 2;
    if (s.get(pos) == Some(&'-')) != has_sep {
        return None;
    }
    pos += has_sep as usize;
    let day = component(s, pos, 2)?;
    if s.len() != pos + 2 || year < 1 {
        return None;
    }
    NaiveDate::from_ymd_opt(year, month, day)
}

/// `parse_hh_mm_ss_ff` of the C datetime module, between `start` and `end`
/// of `s`: [h, m, s, us], and whether it stopped short of the string's end
/// (its return value 1). Reads past `end` as the C code does; what is there is
/// an offset sign or the end of the string, never a digit.
fn hh_mm_ss_ff(s: &[char], start: usize, end: usize) -> Option<([u32; 4], bool)> {
    let get = |i: usize| s.get(i).copied().unwrap_or('\0');
    let mut comps = [0u32; 4];
    let mut p = start;
    let mut has_sep = true;
    let mut i = 0;
    while i < 3 {
        comps[i] = component(s, p, 2)?;
        p += 2;
        let c = get(p);
        p += 1;
        if i == 0 {
            has_sep = c == ':';
        }
        if p >= end {
            // A decimal mark with no digits after it is refused, even before an offset.
            if c == '.' || c == ',' {
                return None;
            }
            return Some((comps, c != '\0'));
        } else if has_sep && c == ':' {
            i += 1;
            continue;
        } else if c == '.' || c == ',' {
            break;
        } else if !has_sep {
            p -= 1;
        } else {
            return None;
        }
        i += 1;
    }
    let to_parse = end.saturating_sub(p).min(6);
    if to_parse > 0 {
        comps[3] = component(s, p, to_parse)? * 10u32.pow(6 - to_parse as u32);
        p += to_parse;
    }
    while get(p).is_ascii_digit() {
        p += 1;
    }
    Some((comps, get(p) != '\0'))
}

/// `parse_isoformat_time` of the C datetime module: the time and its offset
/// in microseconds (None for a naive time).
fn iso_time(s: &[char]) -> Option<(NaiveTime, Option<i64>)> {
    let end = s.len();
    let mut tz = 0;
    loop {
        if matches!(s.get(tz), Some('Z' | '+' | '-')) {
            break;
        }
        tz += 1;
        if tz >= end {
            break;
        }
    }
    let ([h, m, sec, us], short) = hh_mm_ss_ff(s, 0, tz)?;
    let time = NaiveTime::from_hms_micro_opt(h, m, sec, us)?;
    if tz >= end {
        return (!short).then_some((time, None));
    }
    if s[tz] == 'Z' {
        return (tz + 1 == end).then_some((time, Some(0)));
    }
    let sign = if s[tz] == '-' { -1 } else { 1 };
    let ([th, tm, ts, tus], short) = hh_mm_ss_ff(s, tz + 1, end)?;
    if short {
        return None;
    }
    let micros = ((th as i64 * 60 + tm as i64) * 60 + ts as i64) * 1_000_000 + tus as i64;
    // timezone() takes strictly less than a day.
    if micros >= 86_400_000_000 {
        return None;
    }
    Some((time, Some(sign * micros)))
}

/// `datetime.fromisoformat` (Python 3.13, the C module): a naive date and
/// time, and the offset in microseconds when one was given.
fn fromisoformat(text: &str) -> Option<(chrono::NaiveDateTime, Option<i64>)> {
    let s: Vec<char> = text.chars().collect();
    if s.len() < 7 {
        return None;
    }
    let sep = iso_separator(&s)?;
    let date = iso_date(&s[..sep.min(s.len())])?;
    if s.len() <= sep {
        return Some((date.and_time(NaiveTime::MIN), None));
    }
    let (time, offset) = iso_time(&s[sep + 1..])?;
    Some((date.and_time(time), offset))
}

/// `parse_time`: ISO date or date and time. A date is midnight UTC; no offset
/// means UTC.
pub fn parse_time(text: &str) -> Option<DateTime<Utc>> {
    let chars: Vec<char> = text.chars().collect();
    let (naive, offset) = fromisoformat(text).or_else(|| Some((iso_date(&chars)?.and_time(NaiveTime::MIN), None)))?;
    let utc = naive - chrono::Duration::microseconds(offset.unwrap_or(0));
    Some(utc.and_utc())
}

// ---------------------------------------------------------------- numbers

/// The first code point of each run of Unicode decimal digits (0-9), which
/// `Decimal()` reads as ASCII digits.
const DIGIT_ZEROS: &[u32] = &[
    0x30, 0x660, 0x6F0, 0x7C0, 0x966, 0x9E6, 0xA66, 0xAE6, 0xB66, 0xBE6, 0xC66, 0xCE6, 0xD66, 0xDE6, 0xE50, 0xED0,
    0xF20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80, 0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620,
    0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0, 0xFF10, 0x104A0, 0x10D30, 0x11066, 0x110F0, 0x11136, 0x111D0,
    0x112F0, 0x11450, 0x114D0, 0x11650, 0x116C0, 0x11730, 0x118E0, 0x11950, 0x11C50, 0x11D50, 0x11DA0, 0x11F50,
    0x16A60, 0x16AC0, 0x16B50, 0x1D7CE, 0x1D7D8, 0x1D7E2, 0x1D7EC, 0x1D7F6, 0x1E140, 0x1E2F0, 0x1E4F0, 0x1E950,
    0x1FBF0,
];

/// `Decimal(text)` checked as `read_contribution` does (finite, non-zero, at
/// most ±100000), then quantized to cents (half to even). None when refused.
///
/// `Decimal` drops every underscore and reads any Unicode decimal digit. A
/// value so large that Python's `abs()` overflows stops the Python CLI with a
/// traceback; it is refused here like any other.
pub fn import_points(text: &str) -> Option<Decimal> {
    let mut ascii = String::new();
    for c in py_strip(text).chars() {
        if c == '_' {
            continue;
        }
        if c.is_ascii() && c != '\0' {
            ascii.push(c);
            continue;
        }
        let zero = DIGIT_ZEROS.iter().find(|&&z| (z..z + 10).contains(&(c as u32)))?;
        ascii.push(char::from(b'0' + (c as u32 - zero) as u8));
    }
    let (negative, body) = match ascii.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, ascii.strip_prefix('+').unwrap_or(&ascii)),
    };
    let (mantissa, exponent) = match body.find(['e', 'E']) {
        Some(i) => (&body[..i], Some(&body[i + 1..])),
        None => (body, None),
    };
    let all_digits = |s: &str| s.bytes().all(|b| b.is_ascii_digit());
    let (int_part, frac_part) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    if !all_digits(int_part) || !all_digits(frac_part) || (int_part.is_empty() && frac_part.is_empty()) {
        return None;
    }
    let mut exp: i64 = match exponent {
        None => 0,
        Some(e) => {
            let unsigned = e.strip_prefix(['+', '-']).unwrap_or(e);
            if unsigned.is_empty() || !all_digits(unsigned) {
                return None;
            }
            let magnitude = unsigned.trim_start_matches('0');
            // Far past anything that could be at most 100000 or round to a cent.
            let value: i64 = if magnitude.len() > 12 { 1_000_000_000_000 } else { magnitude.parse().unwrap_or(0) };
            if e.starts_with('-') { -value } else { value }
        }
    };
    let mut digits = format!("{int_part}{frac_part}");
    exp -= frac_part.len() as i64;
    let lead = digits.len() - digits.trim_start_matches('0').len();
    digits.drain(..lead);
    let trail = digits.len() - digits.trim_end_matches('0').len();
    digits.truncate(digits.len() - trail);
    exp += trail as i64;
    if digits.is_empty() {
        return None; // zero
    }
    let magnitude = digits.len() as i64 + exp;
    if magnitude > 6 || (magnitude == 6 && !(digits == "1" && exp == 5)) {
        return None;
    }
    // value = digits × 10^exp; cents = value × 100, rounded half to even.
    let shift = exp + 2;
    let cents: u64 = if magnitude < -2 {
        0 // under a thousandth: rounds to zero cents
    } else if shift >= 0 {
        format!("{digits}{}", "0".repeat(shift as usize)).parse().ok()?
    } else {
        let cut = (-shift) as usize;
        let (kept, dropped) = if cut >= digits.len() {
            (String::new(), format!("{}{digits}", "0".repeat(cut - digits.len())))
        } else {
            (digits[..digits.len() - cut].to_owned(), digits[digits.len() - cut..].to_owned())
        };
        let kept: u64 = if kept.is_empty() { 0 } else { kept.parse().ok()? };
        let first = dropped.as_bytes()[0];
        let rest_zero = dropped[1..].bytes().all(|b| b == b'0');
        let up = first > b'5' || (first == b'5' && (!rest_zero || kept % 2 == 1));
        kept + up as u64
    };
    let mut value = Decimal::new(cents as i64, 2);
    value.set_sign_negative(negative);
    Some(value)
}

/// `num` in the CLI: fixed-point text without trailing zeros.
pub fn plain_number(value: &Decimal) -> String {
    let text = value.to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

// ---------------------------------------------------------------- members

#[derive(Debug)]
pub struct MemberRow {
    pub username: String,
    pub email: Option<String>,
    pub role: String,
    pub joined_at: Option<DateTime<Utc>>,
}

#[derive(Debug, Default)]
pub struct MemberResult {
    pub created: Vec<String>,
    /// Already exist (their stored names).
    pub skipped: Vec<String>,
}

/// Header: username, email, role, joined_at; only username required.
pub fn read_members(text: &str) -> Result<Vec<MemberRow>, ImportFailure> {
    let mut out = Vec::new();
    let mut found = Vec::new();
    let mut seen = HashSet::new();
    let now = Utc::now();
    let columns = ["username", "email", "role", "joined_at"];
    for (line, v) in rows(text, &["username"], &columns)? {
        let get = |k: &str| v.get(k).cloned().unwrap_or_default();
        let name = get("username");
        let email = Some(get("email")).filter(|e| !e.is_empty());
        let role = Some(get("role")).filter(|r| !r.is_empty()).unwrap_or_else(|| "member".into());
        if !valid_username(&name) {
            found.push(format!("line {line}: username {} must be 2-64 letters, digits, _ . -", py_repr(&name)));
        } else if seen.contains(&name.to_lowercase()) {
            found.push(format!("line {line}: username {} is listed twice", py_repr(&name)));
        }
        seen.insert(name.to_lowercase());
        if let Some(email) = &email
            && (email.chars().count() > 254 || !valid_email(email))
        {
            found.push(format!("line {line}: {} is not an email address", py_repr(email)));
        }
        if !IMPORT_ROLES.contains(&role.as_str()) {
            found.push(format!("line {line}: role must be member or manager, not {}", py_repr(&role)));
        }
        let mut joined_at = None;
        let joined = get("joined_at");
        if !joined.is_empty() {
            match parse_time(&joined) {
                None => found.push(format!("line {line}: joined_at {} is not a date", py_repr(&joined))),
                Some(t) => {
                    if t > now {
                        found.push(format!("line {line}: joined_at is in the future"));
                    }
                    joined_at = Some(t);
                }
            }
        }
        out.push(MemberRow { username: name, email, role, joined_at });
    }
    if !found.is_empty() {
        return problems(found);
    }
    Ok(out)
}

/// Every account by lowercased name: (id, stored name).
async fn lower_names(db: &mut PgConnection) -> sqlx::Result<HashMap<String, (i64, String)>> {
    let rows: Vec<(i64, String)> = sqlx::query_as("SELECT id, username FROM app_user").fetch_all(db).await?;
    Ok(rows.into_iter().map(|(id, name)| (name.to_lowercase(), (id, name))).collect())
}

/// Imported accounts get a password nobody knows: the member sets their own
/// from a password reset link.
pub async fn import_members(db: &mut PgConnection, rows: &[MemberRow], dry_run: bool) -> sqlx::Result<MemberResult> {
    lock_member_access(db).await?;
    let existing = lower_names(db).await?;
    let mut result = MemberResult::default();
    for row in rows {
        if let Some((_, name)) = existing.get(&row.username.to_lowercase()) {
            result.skipped.push(name.clone());
            continue;
        }
        result.created.push(row.username.clone());
        if dry_run {
            continue;
        }
        let hash = hash_password(&token_urlsafe(32));
        let id: i64 = sqlx::query_scalar(
            "INSERT INTO app_user (username, email, role, password_hash, created_at) \
             VALUES ($1, $2, $3, $4, coalesce($5, now())) RETURNING id",
        )
        .bind(&row.username)
        .bind(&row.email)
        .bind(&row.role)
        .bind(&hash)
        .bind(row.joined_at)
        .fetch_one(&mut *db)
        .await?;
        let target = Target::new("member", Some(id), row.username.clone());
        let details = Map::from_iter([("role".to_owned(), json!(row.role))]);
        activity::record(db, None, "member.imported", target, details).await?;
    }
    Ok(result)
}

// ---------------------------------------------------------------- contribution

#[derive(Debug)]
pub struct EntryRow {
    pub line: usize,
    pub member: String,
    pub points: Decimal,
    pub earned_at: DateTime<Utc>,
    pub reason: String,
}

#[derive(Debug, Default)]
pub struct MemberTotals {
    pub entries: usize,
    pub active: Decimal,
    pub all_time: Decimal,
}

#[derive(Debug, Default)]
pub struct ContributionResult {
    /// By stored name, with the member's id.
    pub added: Vec<(String, i64, MemberTotals)>,
    /// Already imported.
    pub skipped: usize,
}

/// Header: member, points, earned_at, reason.
pub fn read_contribution(text: &str) -> Result<Vec<EntryRow>, ImportFailure> {
    let mut out = Vec::new();
    let mut found = Vec::new();
    let now = Utc::now();
    let columns = ["member", "points", "earned_at", "reason"];
    for (line, v) in rows(text, &columns, &columns)? {
        let get = |k: &str| v.get(k).cloned().unwrap_or_default();
        let points = import_points(&get("points"));
        if points.is_none() {
            found.push(format!(
                "line {line}: points {} must be a non-zero number up to ±{MAX_IMPORT_POINTS}",
                py_repr(&get("points"))
            ));
        }
        let earned = parse_time(&get("earned_at"));
        match earned {
            Some(t) if t > now => found.push(format!("line {line}: earned_at is in the future")),
            Some(_) => {}
            None => found.push(format!("line {line}: earned_at {} is not a date", py_repr(&get("earned_at")))),
        }
        let member = get("member");
        if member.is_empty() {
            found.push(format!("line {line}: member is empty"));
        }
        let reason = get("reason");
        if reason.is_empty() || reason.chars().count() > MAX_REASON {
            found.push(format!("line {line}: reason must be 1-{MAX_REASON} characters"));
        }
        if let (Some(points), Some(earned_at)) = (points, earned) {
            out.push(EntryRow { line, member, points, earned_at, reason });
        }
    }
    if !found.is_empty() {
        return problems(found);
    }
    Ok(out)
}

fn decimal_key(d: &Decimal) -> String {
    d.normalize().to_string()
}

/// Each row becomes an adjustment earned at `earned_at`. An identical
/// adjustment (member, points, time, reason) was imported before and is skipped.
pub async fn import_contribution(
    db: &mut PgConnection,
    rows: &[EntryRow],
    dry_run: bool,
) -> Result<ContributionResult, ImportFailure> {
    let fail = |e: sqlx::Error| ImportFailure::Malformed(format!("database error: {e}"));
    let members = lower_names(db).await.map_err(fail)?;
    let unknown: std::collections::BTreeSet<String> = rows
        .iter()
        .filter(|r| !members.contains_key(&r.member.to_lowercase()))
        .map(|r| format!("line {}: no member {}", r.line, py_repr(&r.member)))
        .collect();
    if !unknown.is_empty() {
        return problems(unknown.into_iter().collect());
    }
    let ids: Vec<i64> = rows.iter().map(|r| members[&r.member.to_lowercase()].0).collect();
    type Stored = (i64, Option<String>, DateTime<Utc>, Option<String>);
    let stored: Vec<Stored> = sqlx::query_as(
        "SELECT member_id, points::text, earned_at, reason FROM contribution_entry \
         WHERE kind = 'adjustment' AND member_id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await
    .map_err(fail)?;
    let mut existing: HashSet<(i64, String, DateTime<Utc>, Option<String>)> = stored
        .into_iter()
        .map(|(id, points, at, reason)| {
            let points = points.and_then(|p| p.parse::<Decimal>().ok()).map(|p| decimal_key(&p)).unwrap_or_default();
            (id, points, at, reason)
        })
        .collect();
    let window = crate::contribution::Settings::load(db).await.map_err(fail)?.window;
    let cutoff = Utc::now() - window;
    let mut result = ContributionResult::default();
    let mut per_member: Vec<(i64, Vec<&EntryRow>)> = Vec::new();
    for row in rows {
        let (id, name) = &members[&row.member.to_lowercase()];
        let key = (*id, decimal_key(&row.points), row.earned_at, Some(row.reason.clone()));
        if existing.contains(&key) {
            result.skipped += 1;
            continue;
        }
        existing.insert(key);
        let at = match result.added.iter().position(|(n, _, _)| n == name) {
            Some(at) => at,
            None => {
                result.added.push((name.clone(), *id, MemberTotals::default()));
                result.added.len() - 1
            }
        };
        let totals = &mut result.added[at].2;
        totals.entries += 1;
        totals.all_time += row.points;
        if row.earned_at > cutoff {
            totals.active += row.points;
        }
        match per_member.iter_mut().find(|(m, _)| m == id) {
            Some((_, list)) => list.push(row),
            None => per_member.push((*id, vec![row])),
        }
    }
    if dry_run {
        return Ok(result);
    }
    for (member_id, member_rows) in &per_member {
        for row in member_rows {
            sqlx::query(
                "INSERT INTO contribution_entry (member_id, kind, points, earned_at, reason) \
                 VALUES ($1, 'adjustment', $2::numeric, $3, $4)",
            )
            .bind(member_id)
            .bind(row.points.to_string())
            .bind(row.earned_at)
            .bind(&row.reason)
            .execute(&mut *db)
            .await
            .map_err(fail)?;
        }
        let name = &result.added.iter().find(|(_, id, _)| id == member_id).expect("added").0;
        let total: Decimal = member_rows.iter().map(|r| r.points).sum();
        let points = total.to_string().parse::<f64>().unwrap_or(0.0);
        let details = Map::from_iter([
            ("entries".to_owned(), json!(member_rows.len())),
            ("points".to_owned(), json!(points)),
        ]);
        let target = Target::new("member", Some(*member_id), name.clone());
        activity::record(db, None, "contribution.imported", target, details).await.map_err(fail)?;
    }
    Ok(result)
}

/// (active, all-time) points per member, as the contribution pages count them.
pub async fn member_totals(db: &mut PgConnection, member_ids: &[i64]) -> sqlx::Result<HashMap<i64, (Decimal, Decimal)>> {
    let window = crate::contribution::Settings::load(db).await?.window;
    let cutoff = Utc::now() - window;
    let rows: Vec<(i64, String, String)> = sqlx::query_as(
        "SELECT member_id, \
         coalesce(sum(coalesce(points, 0)) FILTER (WHERE earned_at > $2), 0)::text, \
         coalesce(sum(coalesce(points, 0)), 0)::text \
         FROM contribution_entry WHERE member_id = ANY($1) GROUP BY member_id",
    )
    .bind(member_ids)
    .bind(cutoff)
    .fetch_all(db)
    .await?;
    Ok(rows
        .into_iter()
        .map(|(id, a, t)| (id, (a.parse().unwrap_or_default(), t.parse().unwrap_or_default())))
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    #[test]
    fn csv_reads_as_python_does() {
        let golden: Value = serde_json::from_str(include_str!("../tests/fixtures/imports_golden.json")).unwrap();
        for case in golden["csv"].as_array().unwrap() {
            let text = case["text"].as_str().unwrap().trim_start_matches('\u{feff}');
            let want: Vec<(usize, Vec<String>)> = serde_json::from_value(case["records"].clone()).unwrap();
            assert_eq!(csv_records(text), want, "{text:?}");
        }
    }

    #[test]
    fn times_read_as_fromisoformat_does() {
        let golden: Value = serde_json::from_str(include_str!("../tests/fixtures/imports_golden.json")).unwrap();
        let mut wrong = Vec::new();
        for case in golden["times"].as_array().unwrap() {
            let text = case["text"].as_str().unwrap();
            let got = parse_time(text).map(|t| t.format("%Y-%m-%dT%H:%M:%S%.6f").to_string());
            let want = match case["utc"].as_str() {
                // Past 9999 in UTC: Python keeps the offset, chrono carries on.
                Some("overflow") => got.clone().filter(|g| g.starts_with("+10000") || g.starts_with("10000")),
                // strftime doesn't pad years before 1000.
                Some(w) => Some(format!("{:0>26}", w)),
                None => None,
            };
            if got != want {
                wrong.push(format!("{text:?}: got {got:?}, want {want:?}"));
            }
        }
        assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    }

    #[test]
    fn points_read_as_decimal_does() {
        let golden: Value = serde_json::from_str(include_str!("../tests/fixtures/imports_golden.json")).unwrap();
        for case in golden["points"].as_array().unwrap() {
            let text = case["text"].as_str().unwrap();
            let got = import_points(text).map(|d| d.to_string());
            // "crash": Python's abs() overflows; refused here.
            let want = case["value"].as_str().filter(|v| *v != "crash");
            assert_eq!(got.as_deref(), want, "{text:?}");
        }
    }

    #[test]
    fn plain_numbers() {
        assert_eq!(plain_number(&"1556.00".parse().unwrap()), "1556");
        assert_eq!(plain_number(&"-3.50".parse().unwrap()), "-3.5");
        assert_eq!(plain_number(&Decimal::ZERO), "0");
        assert_eq!(plain_number(&"100".parse().unwrap()), "100");
    }
}
