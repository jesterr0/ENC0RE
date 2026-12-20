//! Password hashing with Argon2id (the Python core's `enc0re.auth.passwords`).
//!
//! Parameters match argon2-cffi's defaults (t=3, m=64 MiB, p=4, 32-byte hash,
//! 16-byte salt), so hashes stored by the Python core verify here unchanged
//! and are not flagged for rehashing.

use std::sync::LazyLock;

use argon2::password_hash::phc::PasswordHash;
use argon2::password_hash::{PasswordHasher, PasswordVerifier};
use argon2::{Algorithm, Argon2, Params, Version};

pub const MIN_PASSWORD_LENGTH: usize = 10;
pub const MAX_PASSWORD_LENGTH: usize = 1024;

const M_COST: u32 = 65536;
const T_COST: u32 = 3;
const P_COST: u32 = 4;
const OUTPUT_LEN: usize = 32;

fn hasher() -> Argon2<'static> {
    let params = Params::new(M_COST, T_COST, P_COST, Some(OUTPUT_LEN)).expect("valid params");
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
}

/// Verified when the username doesn't exist, so a failed login takes the same
/// time whether or not the account exists.
static DUMMY_HASH: LazyLock<String> =
    LazyLock::new(|| hash_password("timing-equalizer-not-a-password"));

pub fn hash_password(password: &str) -> String {
    // A random 16-byte salt, as argon2-cffi makes.
    hasher().hash_password(password.as_bytes()).expect("argon2 hashing").to_string()
}

/// Argon2 is deliberately slow: call from `spawn_blocking` on request paths.
pub fn verify_password(password_hash: Option<&str>, password: &str) -> bool {
    let stored = password_hash.filter(|h| !h.is_empty());
    let candidate = stored.unwrap_or(DUMMY_HASH.as_str());
    let ok = PasswordHash::new(candidate)
        .map(|parsed| hasher().verify_password(password.as_bytes(), &parsed).is_ok())
        .unwrap_or(false);
    ok && stored.is_some()
}

/// True when the hash was made with other parameters than the current ones.
pub fn needs_rehash(password_hash: &str) -> bool {
    let Ok(parsed) = PasswordHash::new(password_hash) else {
        return true;
    };
    let Ok(params) = Params::try_from(&parsed) else {
        return true;
    };
    parsed.algorithm.as_str() != "argon2id"
        || parsed.version != Some(Version::V0x13.into())
        || params.m_cost() != M_COST
        || params.t_cost() != T_COST
        || params.p_cost() != P_COST
        || params.output_len().unwrap_or(OUTPUT_LEN) != OUTPUT_LEN
}

/// A human-readable reason the password is unacceptable, or None.
pub fn password_problem(password: &str) -> Option<String> {
    // Python's len() counts code points, not bytes.
    let length = password.chars().count();
    if length < MIN_PASSWORD_LENGTH {
        return Some(format!("Password must be at least {MIN_PASSWORD_LENGTH} characters."));
    }
    if length > MAX_PASSWORD_LENGTH {
        return Some("Password is too long.".to_owned());
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        let hash = hash_password("correct horse battery");
        assert!(hash.starts_with("$argon2id$v=19$m=65536,t=3,p=4$"));
        assert!(verify_password(Some(&hash), "correct horse battery"));
        assert!(!verify_password(Some(&hash), "wrong password!"));
        assert!(!needs_rehash(&hash));
    }

    #[test]
    fn missing_or_broken_hash_never_verifies() {
        assert!(!verify_password(None, "timing-equalizer-not-a-password"));
        assert!(!verify_password(Some(""), "anything at all"));
        assert!(!verify_password(Some("not a hash"), "anything at all"));
    }

    #[test]
    fn verifies_an_argon2_cffi_hash() {
        // argon2-cffi PasswordHasher().hash("correct horse battery"), as the Python core stores it.
        let python = "$argon2id$v=19$m=65536,t=3,p=4$MhmSNSI2PYRBaKaA1fcOjg$\
                      Qja2YNwW7r8AdvWyqW7i70dc8lbBUOUs8qcJKtYC8r8";
        assert!(verify_password(Some(python), "correct horse battery"));
        assert!(!verify_password(Some(python), "correct horse battery!"));
        assert!(!needs_rehash(python));
    }

    #[test]
    fn old_parameters_need_rehash() {
        let weak = Argon2::new(
            Algorithm::Argon2id,
            Version::V0x13,
            Params::new(19456, 2, 1, Some(32)).unwrap(),
        )
        .hash_password(b"some password")
        .unwrap()
        .to_string();
        assert!(needs_rehash(&weak));
        assert!(needs_rehash("garbage"));
    }

    #[test]
    fn length_rules_count_characters() {
        assert!(password_problem("short").is_some());
        assert!(password_problem("éééééééééé").is_none());
        assert!(password_problem(&"x".repeat(1025)).is_some());
    }
}

#[cfg(test)]
mod timing {
    #[test]
    #[ignore]
    fn time_verify() {
        let hash = "$argon2id$v=19$m=65536,t=3,p=4$MhmSNSI2PYRBaKaA1fcOjg$Qja2YNwW7r8AdvWyqW7i70dc8lbBUOUs8qcJKtYC8r8";
        let start = std::time::Instant::now();
        for _ in 0..5 {
            assert!(super::verify_password(Some(hash), "correct horse battery"));
        }
        eprintln!("verify: {:?} each", start.elapsed() / 5);
    }
}
