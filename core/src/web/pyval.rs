//! Request bodies checked the way pydantic checks them, for bodies whose 422
//! answers must list every invalid field with its full location (list indexes
//! included) and pydantic's wording.

use axum::body::Bytes;
use serde_json::{Map, Value};

use crate::error::{ApiResult, ValidationErrors};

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
        Err(_) => Err(ValidationErrors::default().field(&["body"], "json_invalid", "JSON decode error").into_error()),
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

#[cfg(test)]
mod tests {
    use super::*;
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
