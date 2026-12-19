//! Timestamps from release sources, read as pydantic's `AwareDatetime` reads
//! them (its `speedate` parser), with the same error messages: adapters see
//! these messages, so they are part of the contract's behaviour.
//!
//! Accepted: `YYYY-MM-DD`, then `T`, `t`, `_` or a space, `HH:MM[:SS[.f]]`
//! (`.` or `,`, extra fraction digits dropped), then `Z`, `z`, `±HH:MM` or
//! `±HHMM`. A string of digits is a Unix timestamp (milliseconds past 2e10).
//! A date alone, or a time without an offset, has no timezone.

use chrono::{DateTime, FixedOffset, NaiveDate, TimeZone, Timelike, Utc};

/// Why a timestamp was refused: pydantic's message.
pub fn parse_aware(text: &str) -> Result<DateTime<FixedOffset>, String> {
    match parse(text)? {
        Some(dt) => Ok(dt),
        None => Err("Input should have timezone info".into()),
    }
}

fn invalid(reason: &str) -> String {
    format!("Input should be a valid datetime or date, {reason}")
}

fn digits(bytes: &[u8], at: usize, n: usize) -> Option<u32> {
    let part = bytes.get(at..at + n)?;
    if part.iter().all(u8::is_ascii_digit) {
        Some(part.iter().fold(0, |acc, b| acc * 10 + u32::from(b - b'0')))
    } else {
        None
    }
}

fn days_in_month(year: i32, month: u32) -> u32 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 => 29,
        _ => 28,
    }
}

fn parse(text: &str) -> Result<Option<DateTime<FixedOffset>>, String> {
    Ok(match parse_any(text)? {
        Naive::Aware(dt) => Some(dt),
        Naive::Local(_) => None,
    })
}

fn parse_any(text: &str) -> Result<Naive, String> {
    if let Some(dt) = unix(text) {
        return Ok(Naive::Aware(dt));
    }
    let b = text.as_bytes();
    if b.len() < 10 {
        return Err(invalid("input is too short"));
    }
    let year = digits(b, 0, 4).ok_or_else(|| invalid("invalid character in year"))? as i32;
    if b[4] != b'-' {
        return Err(invalid("invalid date separator, expected `-`"));
    }
    let month = digits(b, 5, 2).ok_or_else(|| invalid("invalid character in month"))?;
    if b[7] != b'-' {
        return Err(invalid("invalid date separator, expected `-`"));
    }
    let day = digits(b, 8, 2).ok_or_else(|| invalid("invalid character in day"))?;
    if !(1..=12).contains(&month) {
        return Err(invalid("month value is outside expected range of 1-12"));
    }
    if day == 0 || day > days_in_month(year, month) {
        return Err(invalid("day value is outside expected range"));
    }
    let date_only = b.len() == 10;
    // Anything wrong after a good date reads, as pydantic falls back to a date,
    // as extra characters.
    let extra = || invalid("unexpected extra characters at the end of the input");
    let (time, offset) = if date_only { ((0, 0, 0, 0), None) } else { time_part(&b[10..]).ok_or_else(extra)? };
    if year == 0 {
        return Err("Input should be a valid datetime, year 0 is out of range".into());
    }
    let date = NaiveDate::from_ymd_opt(year, month, day).ok_or_else(extra)?;
    let naive = date.and_hms_micro_opt(time.0, time.1, time.2, time.3).ok_or_else(extra)?;
    let Some(offset) = offset else { return Ok(Naive::Local(naive)) };
    let tz = FixedOffset::east_opt(offset).ok_or_else(extra)?;
    Ok(tz.from_local_datetime(&naive).single().map_or(Naive::Local(naive), Naive::Aware))
}

/// A parsed time: with an offset, or without one.
enum Naive {
    Aware(DateTime<FixedOffset>),
    Local(chrono::NaiveDateTime),
}

/// pydantic's lax `datetime`: a time without an offset is kept, here as UTC
/// (the database session's zone).
pub fn parse_lax(text: &str) -> Result<DateTime<chrono::Utc>, String> {
    match parse_any(text)? {
        Naive::Aware(dt) => Ok(dt.with_timezone(&chrono::Utc)),
        Naive::Local(naive) => Ok(naive.and_utc()),
    }
}

type Time = (u32, u32, u32, u32);

/// `T03:04:05.123+05:30` after the date: (time, offset seconds if any).
fn time_part(b: &[u8]) -> Option<(Time, Option<i32>)> {
    if !matches!(b.first(), Some(b'T' | b't' | b'_' | b' ')) {
        return None;
    }
    let hour = digits(b, 1, 2)?;
    if b.get(3) != Some(&b':') {
        return None;
    }
    let minute = digits(b, 4, 2)?;
    let mut at = 6;
    let mut second = 0;
    let mut micro = 0;
    if b.get(at) == Some(&b':') {
        second = digits(b, at + 1, 2)?;
        at += 3;
        if matches!(b.get(at), Some(b'.' | b',')) {
            at += 1;
            let start = at;
            while b.get(at).is_some_and(u8::is_ascii_digit) {
                at += 1;
            }
            if at == start {
                return None;
            }
            let mut frac: String = std::str::from_utf8(&b[start..at]).ok()?.chars().take(6).collect();
            while frac.len() < 6 {
                frac.push('0');
            }
            micro = frac.parse().ok()?;
        }
    }
    if hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    let offset = match &b[at..] {
        [] => None,
        [b'Z' | b'z'] => Some(0),
        [sign @ (b'+' | b'-'), rest @ ..] => {
            let (h, m) = match rest {
                [_, _, b':', _, _] => (digits(rest, 0, 2)?, digits(rest, 3, 2)?),
                [_, _, _, _] => (digits(rest, 0, 2)?, digits(rest, 2, 2)?),
                _ => return None,
            };
            if h > 23 || m > 59 {
                return None;
            }
            let seconds = (h * 3600 + m * 60) as i32;
            Some(if *sign == b'-' { -seconds } else { seconds })
        }
        _ => return None,
    };
    Some(((hour, minute, second, micro), offset))
}

/// A string of digits (with an optional fraction) is a Unix timestamp in UTC.
fn unix(text: &str) -> Option<DateTime<FixedOffset>> {
    let (whole, frac) = text.split_once('.').unwrap_or((text, ""));
    if whole.is_empty() || !whole.bytes().all(|c| c.is_ascii_digit()) || !frac.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let value: f64 = text.parse().ok()?;
    let seconds = if value > 2e10 { value / 1000.0 } else { value };
    let micros = (seconds * 1e6).round() as i64;
    Utc.timestamp_micros(micros).single().map(|dt| dt.fixed_offset())
}

/// A query value read as pydantic reads a `date` (its speedate parser): a
/// date, or a datetime or Unix time at midnight. Errors are (type, message).
pub fn parse_date(text: &str) -> Result<NaiveDate, (&'static str, String)> {
    let b = text.as_bytes();
    let bad = |reason: &str| ("date_from_datetime_parsing", format!("Input should be a valid date or datetime, {reason}"));
    let inexact = || ("date_from_datetime_inexact", "Datetimes provided to dates should have zero time - e.g. be exact dates".to_string());
    if let Some(seconds) = unix_seconds(text) {
        if seconds.fract() != 0.0 || seconds.rem_euclid(86_400.0) != 0.0 {
            return Err(inexact());
        }
        let days = (seconds / 86_400.0) as i64;
        return NaiveDate::from_ymd_opt(1970, 1, 1)
            .and_then(|d| d.checked_add_signed(chrono::Duration::days(days)))
            .ok_or_else(|| bad("input is too short"));
    }
    if b.len() < 10 {
        return Err(bad("input is too short"));
    }
    let year = digits(b, 0, 4).ok_or_else(|| bad("invalid character in year"))? as i32;
    if b[4] != b'-' {
        return Err(bad("invalid date separator, expected `-`"));
    }
    let month = digits(b, 5, 2).ok_or_else(|| bad("invalid character in month"))?;
    if b[7] != b'-' {
        return Err(bad("invalid date separator, expected `-`"));
    }
    let day = digits(b, 8, 2).ok_or_else(|| bad("invalid character in day"))?;
    if !(1..=12).contains(&month) {
        return Err(bad("month value is outside expected range of 1-12"));
    }
    if day == 0 || day > days_in_month(year, month) {
        return Err(bad("day value is outside expected range"));
    }
    if b.len() > 10 {
        if !matches!(b[10], b'T' | b't' | b'_' | b' ') {
            return Err(bad("invalid datetime separator, expected `T`, `t`, `_` or space"));
        }
        if !strict_time(&b[11..]).map_err(bad)? {
            return Err(inexact());
        }
    }
    match NaiveDate::from_ymd_opt(year, month, day) {
        Some(date) if year > 0 => Ok(date),
        _ => Err(("date_parsing", "Input should be a valid date in the format YYYY-MM-DD, year 0 is out of range".to_string())),
    }
}

/// A time with an optional offset, as speedate reads it: whether it is midnight.
fn strict_time(b: &[u8]) -> Result<bool, &'static str> {
    if b.len() < 5 {
        return Err("input is too short");
    }
    let hour = digits(b, 0, 2).ok_or("invalid character in hour")?;
    if hour > 23 {
        return Err("hour value is outside expected range of 0-23");
    }
    if b[2] != b':' {
        return Err("invalid time separator, expected `:`");
    }
    let minute = digits(b, 3, 2).ok_or("invalid character in minute")?;
    if minute > 59 {
        return Err("minute value is outside expected range of 0-59");
    }
    let mut at = 5;
    let mut second = 0;
    let mut fraction = 0;
    if b.get(at) == Some(&b':') {
        second = digits(b, at + 1, 2).ok_or("invalid character in second")?;
        if second > 59 {
            return Err("second value is outside expected range of 0-59");
        }
        at += 3;
        if let Some(&sep @ (b'.' | b',')) = b.get(at) {
            at += 1;
            let start = at;
            while b.get(at).is_some_and(u8::is_ascii_digit) {
                at += 1;
            }
            if at == start {
                return Err(if sep == b'.' {
                    "second fraction digits missing after `.`"
                } else {
                    "second fraction digits missing after `,`"
                });
            }
            fraction = b[start..at.min(start + 6)].iter().fold(0, |acc, d| acc * 10 + u32::from(d - b'0'));
        }
    }
    match b.get(at) {
        None => {}
        Some(b'Z' | b'z') => at += 1,
        Some(b'+' | b'-') => {
            let h = digits(b, at + 1, 2).ok_or("invalid timezone hour")?;
            at += 3;
            if b.get(at) == Some(&b':') {
                at += 1;
            }
            let m = digits(b, at, 2).ok_or("invalid timezone minute")?;
            at += 2;
            if m > 59 {
                return Err("timezone minute value is outside expected range of 0-59");
            }
            if h * 60 + m >= 24 * 60 {
                return Err("timezone offset must be less than 24 hours");
            }
        }
        Some(_) => return Err("invalid timezone sign"),
    }
    if at != b.len() {
        return Err("unexpected extra characters at the end of the input");
    }
    Ok(hour == 0 && minute == 0 && second == 0 && fraction == 0)
}

/// A number (optionally negative, with a fraction) as Unix seconds:
/// milliseconds past 2e10.
fn unix_seconds(text: &str) -> Option<f64> {
    let body = text.strip_prefix('-').unwrap_or(text);
    let (whole, frac) = body.split_once('.').unwrap_or((body, ""));
    if whole.is_empty() || !whole.bytes().all(|c| c.is_ascii_digit()) || !frac.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let value: f64 = text.parse().ok()?;
    Some(if value.abs() > 2e10 { value / 1000.0 } else { value })
}

/// Python's `isoformat()` of an aware time: `+00:00`, six fraction digits when
/// there are microseconds.
pub fn isoformat(dt: &DateTime<FixedOffset>) -> String {
    let base = if dt.nanosecond() / 1000 == 0 {
        dt.format("%Y-%m-%dT%H:%M:%S").to_string()
    } else {
        dt.format("%Y-%m-%dT%H:%M:%S%.6f").to_string()
    };
    let offset = dt.offset().local_minus_utc();
    let sign = if offset < 0 { '-' } else { '+' };
    let abs = offset.abs();
    format!("{base}{sign}{:02}:{:02}", abs / 3600, abs % 3600 / 60)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_like_pydantic() {
        let ok = |s: &str| isoformat(&parse_aware(s).unwrap());
        let err = |s: &str| parse_aware(s).unwrap_err();
        assert_eq!(ok("2026-01-02T03:04:05+0530"), "2026-01-02T03:04:05+05:30");
        assert_eq!(ok("2026-01-02T03:04:05.1234567Z"), "2026-01-02T03:04:05.123456+00:00");
        assert_eq!(ok("2026-01-02_03:04:05z"), "2026-01-02T03:04:05+00:00");
        assert_eq!(ok("2026-01-02T03:04:05-00:00"), "2026-01-02T03:04:05+00:00");
        assert_eq!(ok("2026-01-02T03:04:05,5Z"), "2026-01-02T03:04:05.500000+00:00");
        assert_eq!(ok("2026-01-02T03:04Z"), "2026-01-02T03:04:00+00:00");
        assert_eq!(ok("1700000000"), "2023-11-14T22:13:20+00:00");
        assert_eq!(ok("2026-01-02T03:04:05+23:59"), "2026-01-02T03:04:05+23:59");
        let extra = "Input should be a valid datetime or date, unexpected extra characters at the end of the input";
        for s in ["2026-01-02T03:04:05+05", "2026-01-02T03:04:05.Z", "2026-01-02T3:04:05Z", "2026-01-02T03:04:60Z",
                  "2026-01-02T24:00:00Z", "2026-01-02T03:04:05+24:00", "2026-01-02x03:04:05Z", "2026-01-02T03:04:05 Z",
                  "2026-01-02T03", "2026-01-02T03:04:05+5:30", "2026-01-02T03-04-05Z"] {
            assert_eq!(err(s), extra, "{s}");
        }
        assert_eq!(err("2026-01-02"), "Input should have timezone info");
        assert_eq!(err("2026-01-02T03:04:05"), "Input should have timezone info");
        assert!(err("20260102T030405Z").ends_with("invalid date separator, expected `-`"));
        assert!(err("2026-1-02T00:00:00Z").ends_with("invalid character in month"));
        assert!(err("abcd-01-02T00:00:00Z").ends_with("invalid character in year"));
        assert!(err("2026-02-30T00:00:00Z").ends_with("day value is outside expected range"));
        assert!(err("yesterday").ends_with("input is too short"));
        assert_eq!(err("0000-01-01T00:00:00Z"), "Input should be a valid datetime, year 0 is out of range");
    }

    #[test]
    fn reads_dates_like_pydantic() {
        let ok = |s: &str| parse_date(s).unwrap().to_string();
        let err = |s: &str| {
            let (kind, msg) = parse_date(s).unwrap_err();
            format!("{kind} | {msg}")
        };
        assert_eq!(ok("2024-01-01"), "2024-01-01");
        assert_eq!(ok("2024-01-01T00:00"), "2024-01-01");
        assert_eq!(ok("2024-01-01 00:00:00.000+05:00"), "2024-01-01");
        assert_eq!(ok("2024-01-01T00:00:00-2359"), "2024-01-01");
        assert_eq!(ok("0"), "1970-01-01");
        assert_eq!(ok("86400"), "1970-01-02");
        let inexact = "date_from_datetime_inexact | Datetimes provided to dates should have zero time - e.g. be exact dates";
        for s in ["20240101", "86400.5", "-1", "2024-01-01T01:00:00+01:00", "2024-01-01T00:00:00.000001"] {
            assert_eq!(err(s), inexact, "{s}");
        }
        let cases = [
            ("x", "input is too short"),
            ("2024-1-1", "input is too short"),
            ("1e3", "input is too short"),
            ("2024-01-01T", "input is too short"),
            ("2024-01-01T00:0", "input is too short"),
            ("2024-13-01", "month value is outside expected range of 1-12"),
            ("2024-02-30", "day value is outside expected range"),
            ("2024/01/01", "invalid date separator"),
            ("2024-01-01Z", "invalid datetime separator"),
            ("2024-01-01T24:00", "hour value is outside expected range of 0-23"),
            ("2024-01-01T00-00", "invalid time separator"),
            ("2024-01-01T00:00:", "invalid character in second"),
            ("2024-01-01T00:00:00.", "second fraction digits missing after `.`"),
            ("2024-01-01T00:00:00 ", "invalid timezone sign"),
            ("2024-01-01T00:00:00+5", "invalid timezone hour"),
            ("2024-01-01T00:00:00+05", "invalid timezone minute"),
            ("2024-01-01T00:00:00+05:60", "timezone minute value is outside expected range of 0-59"),
            ("2024-01-01T00:00:00+24:00", "timezone offset must be less than 24 hours"),
            ("2024-01-01T00:00:00Zx", "unexpected extra characters at the end of the input"),
        ];
        for (s, reason) in cases {
            let got = parse_date(s).unwrap_err();
            assert_eq!(got.0, "date_from_datetime_parsing", "{s}");
            assert!(got.1.starts_with("Input should be a valid date or datetime, "), "{s}");
            assert!(got.1.contains(reason), "{s}: {}", got.1);
        }
        assert_eq!(parse_date("0000-01-01").unwrap_err().0, "date_parsing");
    }
}
