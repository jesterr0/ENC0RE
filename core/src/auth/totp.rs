//! Two-factor login: TOTP codes (RFC 6238), recovery codes and login
//! challenges (the Python core's `enc0re.auth.totp`).
//!
//! The authenticator key is stored as base32 text (owner decision 3 in
//! docs/scope/two-factor.md). Recovery codes and challenge tokens are stored as
//! SHA-256 hashes, like sessions and API tokens.

use chrono::{DateTime, Utc};
use data_encoding::BASE32_NOPAD;
use hmac::{Hmac, Mac};
use rand::rngs::OsRng;
use rand::{Rng, RngCore};
use sha1::Sha1;
use sqlx::{FromRow, PgConnection};

use super::{same_secret, sha256_hex, token_urlsafe};
use crate::models::User;

pub const STEP_SECONDS: i64 = 30;
pub const DIGITS: usize = 6;
/// Steps either side of now that are accepted (clock drift).
const DRIFT_STEPS: i64 = 1;

pub const RECOVERY_CODES: usize = 10;
/// No 0/o, 1/l/i: easy to read off a printout.
const RECOVERY_ALPHABET: &[u8] = b"23456789abcdefghjkmnpqrstuvwxyz";
const RECOVERY_LENGTH: usize = 10;
/// The Account page warns below this many unused codes.
pub const RECOVERY_LOW: i64 = 3;

pub const CHALLENGE_MINUTES: i32 = 5;
pub const CHALLENGE_ATTEMPTS: i32 = 5;

pub const REQUIRE_LEVELS: &[&str] = &["off", "managers", "everyone"];

// ---------------------------------------------------------------- TOTP

/// A fresh 160-bit key, base32 without padding (32 characters).
pub fn new_secret() -> String {
    let mut key = [0u8; 20];
    OsRng.fill_bytes(&mut key);
    BASE32_NOPAD.encode(&key)
}

pub fn current_step() -> i64 {
    Utc::now().timestamp().div_euclid(STEP_SECONDS)
}

/// The code for one 30-second step (RFC 4226 HOTP with the step as counter).
pub fn code_at(secret: &str, step: i64) -> String {
    let key = BASE32_NOPAD.decode(secret.trim_end_matches('=').as_bytes()).unwrap_or_default();
    let mut mac = Hmac::<Sha1>::new_from_slice(&key).expect("HMAC takes any key length");
    mac.update(&(step as u64).to_be_bytes());
    let digest = mac.finalize().into_bytes();
    let offset = (digest[19] & 0x0F) as usize;
    let value = u32::from_be_bytes(digest[offset..offset + 4].try_into().expect("4 bytes"))
        & 0x7FFF_FFFF;
    format!("{:0width$}", value % 10u32.pow(DIGITS as u32), width = DIGITS)
}

fn compact(code: &str) -> String {
    code.trim().replace(' ', "")
}

/// A six-digit code (otherwise the value is treated as a recovery code).
pub fn is_code(value: &str) -> bool {
    let value = compact(value);
    value.len() == DIGITS && value.bytes().all(|b| b.is_ascii_digit())
}

/// The step `code` is valid for, within the drift, and later than `last_step`
/// (a code is used once). None when it doesn't match.
pub fn matching_step(secret: &str, code: &str, last_step: Option<i64>, now_step: i64) -> Option<i64> {
    if !is_code(code) {
        return None;
    }
    let code = compact(code);
    (now_step - DRIFT_STEPS..=now_step + DRIFT_STEPS)
        .filter(|candidate| last_step.is_none_or(|last| *candidate > last))
        .find(|candidate| same_secret(&code_at(secret, *candidate), &code))
}

/// The link authenticator apps read from the QR code.
pub fn otpauth_uri(secret: &str, account: &str, issuer: &str) -> String {
    let issuer = if issuer.is_empty() { "Enc0re" } else { issuer };
    let label = quote(&format!("{issuer}:{account}"), false);
    format!(
        "otpauth://totp/{label}?secret={}&issuer={}&digits={DIGITS}&period={STEP_SECONDS}",
        quote(secret, true),
        quote(issuer, true)
    )
}

/// `urllib.parse.quote(s, safe='')`, or `quote_plus` (space as `+`) for query values.
fn quote(s: &str, plus: bool) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => out.push(b as char),
            b' ' if plus => out.push('+'),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// The QR code as an SVG document, made here so the key never leaves the server.
pub fn qr_svg(uri: &str) -> String {
    use qrcode::render::svg;
    use qrcode::{EcLevel, QrCode};
    let code = QrCode::with_error_correction_level(uri.as_bytes(), EcLevel::M)
        .expect("an otpauth URI fits in a QR code");
    code.render::<svg::Color<'_>>()
        .module_dimensions(5, 5)
        .quiet_zone(true)
        .build()
}

/// Check an authenticator code for `user` and mark its step used.
pub async fn check_code(db: &mut PgConnection, user: &mut User, code: &str) -> sqlx::Result<bool> {
    let Some(secret) = user.totp_secret.clone() else {
        return Ok(false);
    };
    // Lock the row so two requests can't both accept the same code.
    let last: Option<i64> =
        sqlx::query_scalar("SELECT totp_last_step FROM app_user WHERE id = $1 FOR UPDATE")
            .bind(user.id)
            .fetch_one(&mut *db)
            .await?;
    user.totp_last_step = last;
    let Some(step) = matching_step(&secret, code, last, current_step()) else {
        return Ok(false);
    };
    sqlx::query("UPDATE app_user SET totp_last_step = $2 WHERE id = $1")
        .bind(user.id)
        .bind(step)
        .execute(&mut *db)
        .await?;
    user.totp_last_step = Some(step);
    Ok(true)
}

/// An authenticator code or an unused recovery code (which is then used up).
pub async fn check_second_factor(
    db: &mut PgConnection,
    user: &mut User,
    value: &str,
) -> sqlx::Result<bool> {
    if is_code(value) {
        check_code(db, user, value).await
    } else {
        use_recovery_code(db, user.id, value).await
    }
}

// ---------------------------------------------------------------- recovery codes

fn normalize(code: &str) -> String {
    code.to_lowercase().chars().filter(|c| c.is_alphanumeric()).collect()
}

/// Replace the member's recovery codes with new ones, shown once.
pub async fn new_recovery_codes(db: &mut PgConnection, user_id: i64) -> sqlx::Result<Vec<String>> {
    sqlx::query("DELETE FROM recovery_code WHERE user_id = $1").bind(user_id).execute(&mut *db).await?;
    let mut codes = Vec::with_capacity(RECOVERY_CODES);
    let mut hashes = Vec::with_capacity(RECOVERY_CODES);
    for _ in 0..RECOVERY_CODES {
        let raw: String = (0..RECOVERY_LENGTH)
            .map(|_| RECOVERY_ALPHABET[OsRng.gen_range(0..RECOVERY_ALPHABET.len())] as char)
            .collect();
        codes.push(format!("{}-{}", &raw[..5], &raw[5..]));
        hashes.push(sha256_hex(&raw));
    }
    sqlx::query("INSERT INTO recovery_code (user_id, code_hash) SELECT $1, unnest($2::text[])")
        .bind(user_id)
        .bind(&hashes)
        .execute(&mut *db)
        .await?;
    Ok(codes)
}

pub async fn use_recovery_code(db: &mut PgConnection, user_id: i64, code: &str) -> sqlx::Result<bool> {
    let raw = normalize(code);
    if raw.chars().count() != RECOVERY_LENGTH {
        return Ok(false);
    }
    let result = sqlx::query(
        "UPDATE recovery_code SET used_at = now() \
         WHERE user_id = $1 AND code_hash = $2 AND used_at IS NULL",
    )
    .bind(user_id)
    .bind(sha256_hex(&raw))
    .execute(db)
    .await?;
    Ok(result.rows_affected() > 0)
}

pub async fn recovery_codes_left(db: &mut PgConnection, user_id: i64) -> sqlx::Result<i64> {
    sqlx::query_scalar("SELECT count(*) FROM recovery_code WHERE user_id = $1 AND used_at IS NULL")
        .bind(user_id)
        .fetch_one(db)
        .await
}

// ---------------------------------------------------------------- on, off

/// Make the pending key live; returns the new recovery codes.
pub async fn turn_on(db: &mut PgConnection, user: &mut User, step: i64) -> sqlx::Result<Vec<String>> {
    let row: (Option<String>, DateTime<Utc>) = sqlx::query_as(
        "UPDATE app_user SET totp_secret = totp_pending_secret, totp_pending_secret = NULL, \
         totp_enabled_at = now(), totp_last_step = $2 WHERE id = $1 \
         RETURNING totp_secret, totp_enabled_at",
    )
    .bind(user.id)
    .bind(step)
    .fetch_one(&mut *db)
    .await?;
    user.totp_secret = row.0;
    user.totp_pending_secret = None;
    user.totp_enabled_at = Some(crate::time::Ts(row.1));
    user.totp_last_step = Some(step);
    new_recovery_codes(db, user.id).await
}

pub async fn turn_off(db: &mut PgConnection, user: &mut User) -> sqlx::Result<()> {
    sqlx::query(
        "UPDATE app_user SET totp_secret = NULL, totp_pending_secret = NULL, \
         totp_enabled_at = NULL, totp_last_step = NULL WHERE id = $1",
    )
    .bind(user.id)
    .execute(&mut *db)
    .await?;
    user.totp_secret = None;
    user.totp_pending_secret = None;
    user.totp_enabled_at = None;
    user.totp_last_step = None;
    sqlx::query("DELETE FROM recovery_code WHERE user_id = $1").bind(user.id).execute(&mut *db).await?;
    sqlx::query("DELETE FROM login_challenge WHERE user_id = $1").bind(user.id).execute(&mut *db).await?;
    Ok(())
}

// ---------------------------------------------------------------- login challenges

#[derive(Clone, Debug, FromRow)]
pub struct LoginChallenge {
    pub id: i64,
    pub user_id: i64,
    pub expires_at: DateTime<Utc>,
    pub attempts: i32,
}

/// Start the code step of a login. Returns the token the client sends back.
pub async fn create_challenge(db: &mut PgConnection, user_id: i64) -> sqlx::Result<String> {
    sqlx::query("DELETE FROM login_challenge WHERE expires_at <= now()").execute(&mut *db).await?;
    let token = token_urlsafe(32);
    sqlx::query(
        "INSERT INTO login_challenge (token_hash, user_id, expires_at) \
         VALUES ($1, $2, now() + make_interval(mins => $3))",
    )
    .bind(sha256_hex(&token))
    .bind(user_id)
    .bind(CHALLENGE_MINUTES)
    .execute(&mut *db)
    .await?;
    Ok(token)
}

/// The live challenge for a token and its member, locked for this transaction, or None.
pub async fn find_challenge(
    db: &mut PgConnection,
    token: &str,
) -> sqlx::Result<Option<(LoginChallenge, User)>> {
    let row: Option<LoginChallenge> = sqlx::query_as(
        "SELECT id, user_id, expires_at, attempts FROM login_challenge \
         WHERE token_hash = $1 FOR UPDATE",
    )
    .bind(sha256_hex(token))
    .fetch_optional(&mut *db)
    .await?;
    let Some(row) = row else {
        return Ok(None);
    };
    let user = User::by_id(&mut *db, row.user_id).await?;
    let live = row.expires_at > Utc::now() && row.attempts < CHALLENGE_ATTEMPTS;
    match user {
        Some(user) if live && user.is_active && user.two_factor_enabled() => Ok(Some((row, user))),
        _ => {
            sqlx::query("DELETE FROM login_challenge WHERE id = $1").bind(row.id).execute(db).await?;
            Ok(None)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SECRET: &str = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";

    #[test]
    fn codes_match_the_python_core() {
        let codes: Vec<String> = [0, 1, 59652, 1234567].iter().map(|s| code_at(SECRET, *s)).collect();
        assert_eq!(codes, ["702218", "503347", "951311", "974161"]);
    }

    #[test]
    fn rfc6238_sha1_vector() {
        // RFC 6238 appendix B: key "12345678901234567890", T = 59 s -> 94287082 (8 digits).
        let secret = BASE32_NOPAD.encode(b"12345678901234567890");
        assert_eq!(code_at(&secret, 1), "287082");
    }

    #[test]
    fn drift_and_reuse() {
        let now = 1000;
        let code = code_at(SECRET, now - 1);
        assert_eq!(matching_step(SECRET, &code, None, now), Some(now - 1));
        assert_eq!(matching_step(SECRET, &format!(" {} {}", &code[..3], &code[3..]), None, now), Some(now - 1));
        assert_eq!(matching_step(SECRET, &code, Some(now - 1), now), None);
        assert_eq!(matching_step(SECRET, &code_at(SECRET, now - 2), None, now), None);
        assert_eq!(matching_step(SECRET, "12345", None, now), None);
    }

    #[test]
    fn uris_match_the_python_core() {
        assert_eq!(
            otpauth_uri(SECRET, "some user", "My Group & Co"),
            "otpauth://totp/My%20Group%20%26%20Co%3Asome%20user?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP\
             &issuer=My+Group+%26+Co&digits=6&period=30"
        );
        assert_eq!(
            otpauth_uri(SECRET, "a", ""),
            "otpauth://totp/Enc0re%3Aa?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Enc0re&digits=6&period=30"
        );
    }

    #[test]
    fn secrets_and_recovery_codes() {
        let secret = new_secret();
        assert_eq!(secret.len(), 32);
        assert_eq!(code_at(&secret, 5).len(), 6);
        assert_eq!(normalize("AbCde-12345"), "abcde12345");
        assert!(is_code("123 456"));
        assert!(!is_code("abcde-12345"));
        assert!(qr_svg(&otpauth_uri(SECRET, "a", "")).contains("<svg"));
    }
}
