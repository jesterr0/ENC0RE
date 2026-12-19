//! Timestamps as the Python core writes them.
//!
//! Pydantic writes `2026-01-02T03:04:05Z`, or `.123000Z` with exactly six
//! digits when there are microseconds; chrono would trim to `.123Z`. `Ts` wraps
//! a UTC time, reads and writes Postgres `timestamptz` unchanged, and
//! serializes in pydantic's form. Use it for every time a response carries.

use std::ops::Deref;

use chrono::{DateTime, Timelike, Utc};
use serde::{Serialize, Serializer};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, sqlx::Type)]
#[sqlx(transparent)]
pub struct Ts(pub DateTime<Utc>);

impl Ts {
    pub fn now() -> Self {
        Ts(Utc::now())
    }
}

impl Deref for Ts {
    type Target = DateTime<Utc>;
    fn deref(&self) -> &DateTime<Utc> {
        &self.0
    }
}

impl From<DateTime<Utc>> for Ts {
    fn from(value: DateTime<Utc>) -> Self {
        Ts(value)
    }
}

/// Pydantic's JSON form.
pub fn pydantic(value: &DateTime<Utc>) -> String {
    if value.nanosecond() / 1000 == 0 {
        value.format("%Y-%m-%dT%H:%M:%SZ").to_string()
    } else {
        value.format("%Y-%m-%dT%H:%M:%S%.6fZ").to_string()
    }
}

/// Python's `datetime.isoformat()` of a UTC time (`+00:00`), as event payloads carry it.
pub fn isoformat(value: &DateTime<Utc>) -> String {
    if value.nanosecond() / 1000 == 0 {
        value.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        value.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

impl Serialize for Ts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&pydantic(&self.0))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    #[test]
    fn matches_pydantic_and_isoformat() {
        let at = |us| Utc.with_ymd_and_hms(2026, 1, 2, 3, 4, 5).unwrap() + chrono::Duration::microseconds(us);
        let json = |us| serde_json::to_string(&Ts(at(us))).unwrap();
        assert_eq!(json(0), "\"2026-01-02T03:04:05Z\"");
        assert_eq!(json(123_000), "\"2026-01-02T03:04:05.123000Z\"");
        assert_eq!(json(100), "\"2026-01-02T03:04:05.000100Z\"");
        assert_eq!(isoformat(&at(0)), "2026-01-02T03:04:05+00:00");
        assert_eq!(isoformat(&at(5)), "2026-01-02T03:04:05.000005+00:00");
    }
}
