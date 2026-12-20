//! Request bodies checked the way pydantic checks them, for bodies whose 422
//! answers must list every invalid field with its full location (list indexes
//! included) and pydantic's wording.

use axum::body::Bytes;
use serde_json::{Map, Value};

use axum::http::StatusCode;

use crate::error::{ApiError, ApiResult, ValidationErrors};

/// A location: field names and list indexes.
pub type Loc = Vec<Value>;

pub fn loc(parts: &[&str]) -> Loc {
    parts.iter().map(|p| Value::from(*p)).collect()
}

pub fn at(base: &Loc, part: impl Into<Value>) -> Loc {
    let mut out = base.clone();
    out.push(part.into());
    out
}

/// The JSON body, or the 422 FastAPI gives for a missing or broken one.
pub fn json_body(body: &Bytes) -> ApiResult<Value> {
    match serde_json::from_slice::<Value>(body) {
        Ok(value) => Ok(value),
        Err(_) if body.is_empty() => {
            Err(ValidationErrors::default().field(&["body"], "missing", "Field required").into_error())
        }
        Err(_) => Err(json_error(body)),
    }
}

/// A model's fields, or `model_attributes_type`.
pub fn model<'a>(errors: &mut ValidationErrors, loc: &Loc, value: &'a Value) -> Option<&'a Map<String, Value>> {
    match value {
        Value::Object(map) => Some(map),
        _ => {
            errors.push_at(
                loc.clone(),
                "model_attributes_type",
                "Input should be a valid dictionary or object to extract fields from",
            );
            None
        }
    }
}

/// A required field, or `missing`.
pub fn required<'a>(errors: &mut ValidationErrors, loc: &Loc, obj: &'a Map<String, Value>, name: &str) -> Option<&'a Value> {
    let found = obj.get(name);
    if found.is_none() {
        errors.push_at(at(loc, name), "missing", "Field required");
    }
    found
}

pub fn string(errors: &mut ValidationErrors, loc: &Loc, value: &Value, min: usize, max: Option<usize>) -> Option<String> {
    let Value::String(s) = value else {
        errors.push_at(loc.clone(), "string_type", "Input should be a valid string");
        return None;
    };
    let n = s.chars().count();
    if n < min {
        let plural = if min == 1 { "" } else { "s" };
        errors.push_at(loc.clone(), "string_too_short", format!("String should have at least {min} character{plural}"));
        return None;
    }
    if let Some(max) = max.filter(|m| n > *m) {
        let plural = if max == 1 { "" } else { "s" };
        errors.push_at(loc.clone(), "string_too_long", format!("String should have at most {max} character{plural}"));
        return None;
    }
    Some(s.clone())
}

/// A string matching `pattern` (checked by `ok`).
pub fn patterned(errors: &mut ValidationErrors, loc: &Loc, value: &Value, pattern: &str, ok: impl Fn(&str) -> bool) -> Option<String> {
    let s = string(errors, loc, value, 0, None)?;
    if !ok(&s) {
        errors.push_at(loc.clone(), "string_pattern_mismatch", format!("String should match pattern '{pattern}'"));
        return None;
    }
    Some(s)
}

/// A list's items, checked for length the way pydantic-core does: too many
/// items is the only error; too few is reported once the items are valid.
pub fn list<'a, T>(
    errors: &mut ValidationErrors,
    loc: &Loc,
    value: &'a Value,
    min: usize,
    max: Option<usize>,
    mut item: impl FnMut(&mut ValidationErrors, &Loc, &'a Value) -> Option<T>,
) -> Option<Vec<T>> {
    let Value::Array(items) = value else {
        errors.push_at(loc.clone(), "list_type", "Input should be a valid list");
        return None;
    };
    if let Some(max) = max.filter(|m| items.len() > *m) {
        let plural = if max == 1 { "" } else { "s" };
        errors.push_at(
            loc.clone(),
            "too_long",
            format!("List should have at most {max} item{plural} after validation, not {}", items.len()),
        );
        return None;
    }
    let mut own = ValidationErrors::default();
    let out: Vec<Option<T>> = items.iter().enumerate().map(|(i, v)| item(&mut own, &at(loc, i), v)).collect();
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    if items.len() < min {
        let plural = if min == 1 { "" } else { "s" };
        errors.push_at(
            loc.clone(),
            "too_short",
            format!("List should have at least {min} item{plural} after validation, not {}", items.len()),
        );
        return None;
    }
    out.into_iter().collect()
}

/// `Literal[...]`: "Input should be 'a', 'b' or 'c'".
pub fn literal(errors: &mut ValidationErrors, loc: &Loc, value: &Value, allowed: &[&str]) -> Option<String> {
    if let Some(s) = value.as_str().filter(|s| allowed.contains(s)) {
        return Some(s.to_owned());
    }
    let quoted: Vec<String> = allowed.iter().map(|a| format!("'{a}'")).collect();
    let expected = match quoted.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} or {last}", rest.join(", ")),
        _ => quoted.join(""),
    };
    errors.push_at(loc.clone(), "literal_error", format!("Input should be {expected}"));
    None
}

fn bounds<T: PartialOrd + std::fmt::Display>(
    errors: &mut ValidationErrors,
    loc: &Loc,
    n: T,
    min: Option<T>,
    max: Option<T>,
) -> Option<T> {
    if let Some(min) = min.filter(|m| n < *m) {
        errors.push_at(loc.clone(), "greater_than_equal", format!("Input should be greater than or equal to {min}"));
        return None;
    }
    if let Some(max) = max.filter(|m| n > *m) {
        errors.push_at(loc.clone(), "less_than_equal", format!("Input should be less than or equal to {max}"));
        return None;
    }
    Some(n)
}

/// `int` in lax mode: booleans, whole floats and numeric strings are accepted.
pub fn int(errors: &mut ValidationErrors, loc: &Loc, value: &Value, min: Option<i64>, max: Option<i64>) -> Option<i64> {
    let n = match value {
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Number(n) if n.is_i64() => n.as_i64(),
        Value::Number(n) => match n.as_f64() {
            Some(f) if f.fract() == 0.0 && f.abs() < 9.2e18 => Some(f as i64),
            Some(_) => {
                errors.push_at(loc.clone(), "int_from_float", "Input should be a valid integer, got a number with a fractional part");
                return None;
            }
            None => None,
        },
        Value::String(s) => match s.trim().parse::<i64>() {
            Ok(n) => Some(n),
            Err(_) => {
                errors.push_at(loc.clone(), "int_parsing", "Input should be a valid integer, unable to parse string as an integer");
                return None;
            }
        },
        _ => None,
    };
    let Some(n) = n else {
        errors.push_at(loc.clone(), "int_type", "Input should be a valid integer");
        return None;
    };
    bounds(errors, loc, n, min, max)
}

/// `float` in lax mode: booleans, numbers and numeric strings.
pub fn float(errors: &mut ValidationErrors, loc: &Loc, value: &Value, min: Option<i64>, max: Option<i64>) -> Option<f64> {
    let n = match value {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Number(n) => n.as_f64(),
        Value::String(s) => match s.trim().parse::<f64>() {
            Ok(n) => Some(n),
            Err(_) => {
                errors.push_at(loc.clone(), "float_parsing", "Input should be a valid number, unable to parse string as a number");
                return None;
            }
        },
        _ => None,
    };
    let Some(n) = n else {
        errors.push_at(loc.clone(), "float_type", "Input should be a valid number");
        return None;
    };
    // Bounds print as the model wrote them (integers).
    if let Some(m) = min.filter(|m| n < *m as f64) {
        errors.push_at(loc.clone(), "greater_than_equal", format!("Input should be greater than or equal to {m}"));
        return None;
    }
    if let Some(m) = max.filter(|m| n > *m as f64) {
        errors.push_at(loc.clone(), "less_than_equal", format!("Input should be less than or equal to {m}"));
        return None;
    }
    Some(n)
}

/// `bool` in lax mode: 0/1 and the usual words ("yes", "off", ...).
pub fn boolean(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<bool> {
    let parsing = |errors: &mut ValidationErrors| {
        errors.push_at(loc.clone(), "bool_parsing", "Input should be a valid boolean, unable to interpret input");
        None
    };
    match value {
        Value::Bool(b) => Some(*b),
        Value::Number(n) => match n.as_f64() {
            Some(0.0) => Some(false),
            Some(1.0) => Some(true),
            _ => parsing(errors),
        },
        Value::String(s) => match s.to_lowercase().as_str() {
            "0" | "off" | "f" | "false" | "n" | "no" => Some(false),
            "1" | "on" | "t" | "true" | "y" | "yes" => Some(true),
            _ => parsing(errors),
        },
        _ => {
            errors.push_at(loc.clone(), "bool_type", "Input should be a valid boolean");
            None
        }
    }
}

/// A model validator's refusal: `value_error` at the model's own location.
pub fn value_error(errors: &mut ValidationErrors, loc: &Loc, message: impl std::fmt::Display) {
    errors.push_at(loc.clone(), "value_error", format!("Value error, {message}"));
}

/// Python's `str.strip()` whitespace: Unicode whitespace plus the ASCII
/// separators (\x1c-\x1f) Rust's `trim` leaves alone.
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
}

/// Python's `repr()` of a string: single quotes unless the text holds a
/// single quote and no double quote; backslashes, the quote and control
/// characters escaped.
pub fn py_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || (0x7F..0xA0).contains(&(c as u32)) => out.push_str(&format!("\\x{:02x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Python's `int()` of a string: surrounding whitespace, a sign, and
/// underscores between digits.
pub fn py_int(text: &str) -> Option<i64> {
    let t = text.trim();
    let digits = t.strip_prefix(['+', '-']).unwrap_or(t);
    if digits.is_empty() || digits.starts_with('_') || digits.ends_with('_') || digits.contains("__") {
        return None;
    }
    if !digits.chars().all(|c| c.is_ascii_digit() || c == '_') {
        return None;
    }
    t.replace('_', "").parse().ok()
}

/// FastAPI's answer to a body that isn't JSON: 422 `json_invalid` at
/// `["body", <char offset>]`, the offset where Python's `json` module stopped;
/// 400 when the bytes aren't UTF-8.
pub fn json_error(body: &[u8]) -> ApiError {
    let Ok(text) = std::str::from_utf8(body.strip_prefix(b"\xef\xbb\xbf").unwrap_or(body)) else {
        return ApiError::new(StatusCode::BAD_REQUEST, "There was an error parsing the body");
    };
    let chars: Vec<char> = text.chars().collect();
    let pos = python_json_error(&chars).unwrap_or(0);
    let mut errors = ValidationErrors::default();
    errors.push_at(vec![Value::from("body"), Value::from(pos)], "json_invalid", "JSON decode error");
    errors.into_error()
}

/// Where CPython's json scanner (its C speedups) reports an error: None when
/// it would accept the text.
fn python_json_error(s: &[char]) -> Option<usize> {
    let ws = |mut i: usize| {
        while i < s.len() && matches!(s[i], ' ' | '\t' | '\n' | '\r') {
            i += 1;
        }
        i
    };
    let start = ws(0);
    match scan_once(s, start, &ws) {
        Ok(end) => {
            let end = ws(end);
            (end != s.len()).then_some(end)
        }
        Err(pos) => Some(pos),
    }
}

fn scan_once(s: &[char], idx: usize, ws: &dyn Fn(usize) -> usize) -> Result<usize, usize> {
    let word = |w: &str| {
        let w: Vec<char> = w.chars().collect();
        s.get(idx..idx + w.len()) == Some(&w[..])
    };
    let Some(&c) = s.get(idx) else { return Err(idx) };
    match c {
        '"' => return scan_string(s, idx + 1),
        '{' => return scan_object(s, idx + 1, ws),
        '[' => return scan_array(s, idx + 1, ws),
        'n' if word("null") => return Ok(idx + 4),
        't' if word("true") => return Ok(idx + 4),
        'f' if word("false") => return Ok(idx + 5),
        'N' if word("NaN") => return Ok(idx + 3),
        'I' if word("Infinity") => return Ok(idx + 8),
        '-' if word("-Infinity") => return Ok(idx + 9),
        _ => {}
    }
    let digit = |i: usize| s.get(i).is_some_and(char::is_ascii_digit);
    let mut i = idx;
    if s[i] == '-' {
        i += 1;
        if i >= s.len() {
            return Err(idx);
        }
    }
    if matches!(s[i], '1'..='9') {
        i += 1;
        while digit(i) {
            i += 1;
        }
    } else if s[i] == '0' {
        i += 1;
    } else {
        return Err(idx);
    }
    if i + 1 < s.len() && s[i] == '.' && digit(i + 1) {
        i += 2;
        while digit(i) {
            i += 1;
        }
    }
    if i + 1 < s.len() && matches!(s[i], 'e' | 'E') {
        let e_start = i;
        i += 1;
        if i + 1 < s.len() && matches!(s[i], '-' | '+') {
            i += 1;
        }
        while digit(i) {
            i += 1;
        }
        if !digit(i - 1) {
            i = e_start;
        }
    }
    Ok(i)
}

/// From just after the opening quote; the index after the closing one.
fn scan_string(s: &[char], mut end: usize) -> Result<usize, usize> {
    let begin = end - 1;
    let hex = |c: char| c.is_ascii_hexdigit();
    loop {
        let mut next = end;
        let mut c = '\0';
        while next < s.len() {
            c = s[next];
            if c == '"' || c == '\\' {
                break;
            }
            if (c as u32) <= 0x1f {
                return Err(next);
            }
            next += 1;
        }
        if next >= s.len() {
            return Err(begin);
        }
        next += 1;
        if c == '"' {
            return Ok(next);
        }
        if next == s.len() {
            return Err(begin);
        }
        if s[next] != 'u' {
            end = next + 1;
            if !matches!(s[next], '"' | '\\' | '/' | 'b' | 'f' | 'n' | 'r' | 't') {
                return Err(end - 2);
            }
            continue;
        }
        next += 1;
        end = next + 4;
        if end >= s.len() {
            return Err(next - 1);
        }
        let mut value = 0u32;
        while next < end {
            if !hex(s[next]) {
                return Err(end - 5);
            }
            value = value * 16 + s[next].to_digit(16).unwrap_or(0);
            next += 1;
        }
        // A high surrogate may be followed by its low half.
        if (0xd800..=0xdbff).contains(&value) && end + 6 < s.len() && s[next] == '\\' && s[next + 1] == 'u' {
            next += 2;
            end += 6;
            while next < end {
                if !hex(s[next]) {
                    return Err(end - 5);
                }
                next += 1;
            }
        }
    }
}

fn scan_object(s: &[char], mut idx: usize, ws: &dyn Fn(usize) -> usize) -> Result<usize, usize> {
    idx = ws(idx);
    if s.get(idx) == Some(&'}') {
        return Ok(idx + 1);
    }
    loop {
        if s.get(idx) != Some(&'"') {
            return Err(idx);
        }
        idx = ws(scan_string(s, idx + 1)?);
        if s.get(idx) != Some(&':') {
            return Err(idx);
        }
        idx = ws(scan_once(s, ws(idx + 1), ws)?);
        if s.get(idx) == Some(&'}') {
            return Ok(idx + 1);
        }
        if s.get(idx) != Some(&',') {
            return Err(idx);
        }
        let comma = idx;
        idx = ws(idx + 1);
        if s.get(idx) == Some(&'}') {
            return Err(comma);
        }
    }
}

fn scan_array(s: &[char], mut idx: usize, ws: &dyn Fn(usize) -> usize) -> Result<usize, usize> {
    idx = ws(idx);
    if s.get(idx) == Some(&']') {
        return Ok(idx + 1);
    }
    loop {
        idx = ws(scan_once(s, idx, ws)?);
        if s.get(idx) == Some(&']') {
            return Ok(idx + 1);
        }
        if s.get(idx) != Some(&',') {
            return Err(idx);
        }
        let comma = idx;
        idx = ws(idx + 1);
        if s.get(idx) == Some(&']') {
            return Err(comma);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repr_as_python_writes_it() {
        // Checked against CPython 3.13's repr().
        assert_eq!(py_repr("redux"), "'redux'");
        assert_eq!(py_repr("director's cut"), "\"director's cut\"");
        assert_eq!(py_repr("a'b\\c"), "\"a'b\\\\c\"");
        assert_eq!(py_repr("both ' and \""), "'both \\' and \"'");
        assert_eq!(py_repr("line\nbreak\ttab"), "'line\\nbreak\\ttab'");
        assert_eq!(py_repr("bell\u{7}del\u{7f}"), "'bell\\x07del\\x7f'");
        assert_eq!(py_repr("café"), "'café'");
    }

    #[test]
    fn json_errors_where_python_reports_them() {
        let pos = |t: &str| python_json_error(&t.chars().collect::<Vec<_>>());
        let cases: &[(&str, Option<usize>)] = &[
            ("{", Some(1)), ("{\"a\": }", Some(6)), ("[1,", Some(3)), ("x", Some(0)), ("{\"a\":1}x", Some(7)),
            ("{\"é\": tru}", Some(6)), ("{\"a\":1,}", Some(6)), ("\n\n  {\"a\" 1}", Some(9)), ("\"abc", Some(0)),
            (r#"{"a":"\q"}"#, Some(6)), ("[1 2]", Some(3)), ("  ", Some(2)), ("{\"a\":01}", Some(6)), ("nul", Some(0)),
            ("{\"a\":-}", Some(5)), (r#"["\u12"]"#, Some(3)), ("[1.]", Some(2)), ("[1e]", Some(2)),
            ("{\"a\":\"x\ty\"}", Some(7)), ("{\"ééé\":", Some(7)), ("[NaN]", None), ("{\"a\":1} ", None),
        ];
        for (text, want) in cases {
            assert_eq!(pos(text), *want, "{text:?}");
        }
    }
    use serde_json::json;

    #[test]
    fn literal_messages() {
        let mut e = ValidationErrors::default();
        literal(&mut e, &loc(&["body", "x"]), &json!("z"), &["a", "b", "c"]);
        literal(&mut e, &loc(&["body", "x"]), &json!(1), &["a", "b"]);
        let detail = e.into_error();
        let text = format!("{detail:?}");
        assert!(text.contains("Input should be 'a', 'b' or 'c'"), "{text}");
        assert!(text.contains("Input should be 'a' or 'b'"), "{text}");
    }

    #[test]
    fn too_long_wins_over_items() {
        let mut e = ValidationErrors::default();
        let out = list(&mut e, &loc(&["body", "l"]), &json!([1, 2, 3]), 1, Some(2), |e, l, v| string(e, l, v, 0, None));
        assert!(out.is_none());
        assert!(format!("{:?}", e.into_error()).contains("at most 2 items after validation, not 3"));
    }
}
