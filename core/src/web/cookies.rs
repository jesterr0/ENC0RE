//! Reading the Cookie header and writing the session cookie.

use axum::http::header::{COOKIE, SET_COOKIE};
use axum::http::{HeaderMap, HeaderValue};

use crate::config::Config;

pub fn get<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers
        .get_all(COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .filter_map(|pair| pair.trim().split_once('='))
        .find(|(k, _)| *k == name)
        .map(|(_, v)| v.trim_matches('"'))
}

/// Set the session cookie: HttpOnly, SameSite=Lax, Secure unless configured off.
pub fn set_session(headers: &mut HeaderMap, config: &Config, token: &str) {
    let mut cookie = format!(
        "{}={}; HttpOnly; Max-Age={}; Path=/; SameSite=lax",
        config.session_cookie_name,
        token,
        config.session_days * 86400
    );
    if config.secure_cookies {
        cookie.push_str("; Secure");
    }
    if let Ok(value) = HeaderValue::from_str(&cookie) {
        headers.append(SET_COOKIE, value);
    }
}

/// Remove the session cookie, as Starlette's `delete_cookie` does.
pub fn clear_session(headers: &mut HeaderMap, config: &Config) {
    let mut cookie = format!(
        "{}=\"\"; expires=Thu, 01 Jan 1970 00:00:00 GMT; HttpOnly; Max-Age=0; Path=/; SameSite=lax",
        config.session_cookie_name
    );
    if config.secure_cookies {
        cookie.push_str("; Secure");
    }
    if let Ok(value) = HeaderValue::from_str(&cookie) {
        headers.append(SET_COOKIE, value);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_a_cookie_among_several() {
        let mut headers = HeaderMap::new();
        headers.insert(COOKIE, HeaderValue::from_static("a=1; enc0re_session=tok; b=2"));
        assert_eq!(get(&headers, "enc0re_session"), Some("tok"));
        assert_eq!(get(&headers, "missing"), None);
    }
}
