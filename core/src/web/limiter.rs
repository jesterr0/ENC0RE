//! A limit on failed attempts per client address, in a sliding window
//! (the Python core's `FailureLimiter`).
//!
//! Kept in memory: the web server is one process, and a restart forgetting
//! the counts is harmless.

use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// Failed logins allowed per client address within the window.
pub const LOGIN_FAILURES: usize = 10;
pub const LOGIN_WINDOW: Duration = Duration::from_secs(15 * 60);
/// Password reset requests (sign-in page) per client address within the window.
pub const RESET_REQUESTS: usize = 5;
pub const RESET_REQUEST_WINDOW: Duration = Duration::from_secs(60 * 60);

const MAX_KEYS: usize = 10_000;

pub struct FailureLimiter {
    limit: usize,
    window: Duration,
    what: &'static str,
    // Insertion order is kept so a flood forgets the oldest keys first.
    state: Mutex<Inner>,
}

#[derive(Default)]
struct Inner {
    failures: HashMap<String, VecDeque<Instant>>,
    order: VecDeque<String>,
}

impl FailureLimiter {
    pub fn new(limit: usize, window: Duration, what: &'static str) -> Self {
        Self { limit, window, what, state: Mutex::new(Inner::default()) }
    }

    /// Seconds until `key` may try again, or None when it may try now.
    pub fn retry_after(&self, key: &str) -> Option<u64> {
        self.retry_after_at(key, Instant::now())
    }

    pub fn fail(&self, key: &str) {
        self.fail_at(key, Instant::now());
    }

    pub fn clear(&self, key: &str) {
        let mut inner = self.state.lock().expect("limiter lock");
        if inner.failures.remove(key).is_some() {
            inner.order.retain(|k| k != key);
        }
    }

    fn retry_after_at(&self, key: &str, now: Instant) -> Option<u64> {
        let mut inner = self.state.lock().expect("limiter lock");
        let window = self.window;
        let times = inner.failures.get_mut(key)?;
        drop_old(times, now, window);
        if times.is_empty() {
            inner.failures.remove(key);
            inner.order.retain(|k| k != key);
            return None;
        }
        if times.len() < self.limit {
            return None;
        }
        let until = times[0] + window;
        let wait = until.saturating_duration_since(now);
        Some(wait.as_secs_f64().ceil().max(1.0) as u64)
    }

    fn fail_at(&self, key: &str, now: Instant) {
        let mut inner = self.state.lock().expect("limiter lock");
        if !inner.failures.contains_key(key) {
            if inner.failures.len() >= MAX_KEYS {
                sweep(&mut inner, now, self.window);
            }
            inner.order.push_back(key.to_owned());
        }
        let times = inner.failures.entry(key.to_owned()).or_default();
        drop_old(times, now, self.window);
        times.push_back(now);
        if times.len() == self.limit {
            tracing::warn!(
                target: "enc0re.auth",
                "login: {} {} from {} within {} min; refusing more for now",
                self.limit,
                self.what,
                key,
                self.window.as_secs() / 60
            );
        }
    }
}

fn drop_old(times: &mut VecDeque<Instant>, now: Instant, window: Duration) {
    while let Some(&first) = times.front() {
        if now.saturating_duration_since(first) >= window {
            times.pop_front();
        } else {
            break;
        }
    }
}

fn sweep(inner: &mut Inner, now: Instant, window: Duration) {
    inner.failures.retain(|_, times| {
        drop_old(times, now, window);
        !times.is_empty()
    });
    let Inner { failures, order } = inner;
    order.retain(|k| failures.contains_key(k));
    // Still full (a flood from many addresses): forget the oldest entries.
    while failures.len() >= MAX_KEYS {
        match order.pop_front() {
            Some(oldest) => {
                failures.remove(&oldest);
            }
            None => break,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_after_limit_and_recovers() {
        let limiter = FailureLimiter::new(3, Duration::from_secs(60), "failed attempts");
        let t0 = Instant::now();
        for i in 0..2 {
            limiter.fail_at("1.2.3.4", t0 + Duration::from_secs(i));
            assert_eq!(limiter.retry_after_at("1.2.3.4", t0 + Duration::from_secs(i)), None);
        }
        limiter.fail_at("1.2.3.4", t0 + Duration::from_secs(2));
        assert_eq!(limiter.retry_after_at("1.2.3.4", t0 + Duration::from_secs(2)), Some(58));
        assert_eq!(limiter.retry_after_at("5.6.7.8", t0), None);
        // The first failure leaves the window at t0+60.
        assert_eq!(limiter.retry_after_at("1.2.3.4", t0 + Duration::from_secs(60)), None);
    }

    #[test]
    fn clear_forgets_a_key() {
        let limiter = FailureLimiter::new(1, Duration::from_secs(60), "failed attempts");
        limiter.fail("k");
        assert!(limiter.retry_after("k").is_some());
        limiter.clear("k");
        assert!(limiter.retry_after("k").is_none());
    }
}
