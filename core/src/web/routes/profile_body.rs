//! A variant profile sent by a manager, checked as pydantic checks the Python
//! core's `ProfileDef` (field errors with their location, then each model's
//! own checks as `value_error` at the model's location).

use std::collections::{BTreeMap, HashMap, HashSet};

use serde_json::{Map, Value};

use crate::error::ValidationErrors;
use crate::variants::{
    AttributeDef, MAX_ALIASES, MAX_ATTRIBUTES, MAX_QUALIFIER_VALUES, MAX_QUALIFIERS, MAX_VARIANTS, ProfileDef,
    QualifierDef, ValueDef, alias_words, carried, is_slug, variant_key,
};
use crate::web::pyval::{Loc, at, list, model, patterned, py_repr, required, string, value_error};

const SLUG: &str = "^[a-z0-9][a-z0-9-]{0,31}$";

fn key(errors: &mut ValidationErrors, loc: &Loc, obj: &Map<String, Value>) -> Option<String> {
    required(errors, loc, obj, "key").and_then(|v| patterned(errors, &at(loc, "key"), v, SLUG, is_slug))
}

fn label(errors: &mut ValidationErrors, loc: &Loc, obj: &Map<String, Value>) -> Option<String> {
    required(errors, loc, obj, "label").and_then(|v| string(errors, &at(loc, "label"), v, 1, Some(40)))
}

fn strings(errors: &mut ValidationErrors, loc: &Loc, obj: &Map<String, Value>, name: &str, max: usize) -> Option<Vec<String>> {
    match obj.get(name) {
        None => Some(Vec::new()),
        Some(v) => list(errors, &at(loc, name), v, 0, Some(max), |e, l, item| string(e, l, item, 0, None)),
    }
}

fn value_def(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<ValueDef> {
    let obj = model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let key = key(&mut own, loc, obj);
    let label = label(&mut own, loc, obj);
    let aliases = strings(&mut own, loc, obj, "aliases", MAX_ALIASES);
    let carries = strings(&mut own, loc, obj, "carries", 31);
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let (key, label, aliases, carries) = (key?, label?, aliases?, carries?);
    let mut cleaned: Vec<String> = Vec::new();
    for alias in &aliases {
        let alias = alias.trim();
        if alias.is_empty() || alias.chars().count() > 60 || alias_words(alias).is_empty() {
            value_error(errors, loc, format!("aliases of {} must have 1 to 60 characters", py_repr(&key)));
            return None;
        }
        if !cleaned.iter().any(|c| c == alias) {
            cleaned.push(alias.to_owned());
        }
    }
    let mut seen = HashSet::new();
    let carries = carries.into_iter().filter(|c| seen.insert(c.clone())).collect();
    Some(ValueDef { key, label, aliases: cleaned, carries })
}

fn values(errors: &mut ValidationErrors, loc: &Loc, obj: &Map<String, Value>, max: usize) -> Option<Vec<ValueDef>> {
    required(errors, loc, obj, "values").and_then(|v| list(errors, &at(loc, "values"), v, 1, Some(max), value_def))
}

/// Duplicate keys, or one spelling naming two values.
fn check_values(kind: &str, key: &str, values: &[ValueDef]) -> Result<(), String> {
    let mut keys = HashSet::new();
    if !values.iter().all(|v| keys.insert(v.key.as_str())) {
        return Err(format!("{kind} {} has duplicate values", py_repr(key)));
    }
    let mut owner: HashMap<String, &str> = HashMap::new();
    for value in values {
        let mut spellings: Vec<String> = value.spellings().into_iter().collect();
        spellings.sort();
        for spelling in spellings {
            let first = *owner.entry(spelling.clone()).or_insert(&value.key);
            if first != value.key {
                return Err(format!("{} names both {} and {}", py_repr(&spelling), py_repr(first), py_repr(&value.key)));
            }
        }
    }
    Ok(())
}

fn attribute_def(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<AttributeDef> {
    let obj = model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let key = key(&mut own, loc, obj);
    let label = label(&mut own, loc, obj);
    let values = values(&mut own, loc, obj, 32);
    let default = match obj.get("default") {
        None | Some(Value::Null) => Some(None),
        Some(v) => string(&mut own, &at(loc, "default"), v, 0, None).map(Some),
    };
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let def = AttributeDef { key: key?, label: label?, values: values?, default: default? };
    let checked = check_values("attribute", &def.key, &def.values).and_then(|()| {
        let keys: HashSet<&str> = def.values.iter().map(|v| v.key.as_str()).collect();
        for value in &def.values {
            for c in &value.carries {
                if *c == value.key || !keys.contains(c.as_str()) {
                    return Err(format!(
                        "{} can only carry other values of {}, not {}",
                        py_repr(&value.key),
                        py_repr(&def.key),
                        py_repr(c)
                    ));
                }
            }
        }
        carried(&def.values)?;
        match &def.default {
            Some(d) if !keys.contains(d.as_str()) => {
                Err(format!("default of {} must be one of its values", py_repr(&def.key)))
            }
            _ => Ok(()),
        }
    });
    if let Err(message) = checked {
        value_error(errors, loc, message);
        return None;
    }
    Some(def)
}

fn qualifier_def(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<QualifierDef> {
    let obj = model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let key = key(&mut own, loc, obj);
    let label = label(&mut own, loc, obj);
    let values = values(&mut own, loc, obj, MAX_QUALIFIER_VALUES);
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let def = QualifierDef { key: key?, label: label?, values: values? };
    let checked = check_values("qualifier", &def.key, &def.values).and_then(|()| {
        if def.values.iter().any(|v| !v.carries.is_empty()) {
            Err(format!("values of qualifier {} can't carry other values", py_repr(&def.key)))
        } else {
            Ok(())
        }
    });
    if let Err(message) = checked {
        value_error(errors, loc, message);
        return None;
    }
    Some(def)
}

/// `dict[str, str]`, keeping the order it was sent in (for messages).
fn assignment(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<Vec<(String, String)>> {
    let Value::Object(map) = value else {
        errors.push_at(loc.clone(), "dict_type", "Input should be a valid dictionary");
        return None;
    };
    let mut own = ValidationErrors::default();
    let out: Vec<(String, String)> = map
        .iter()
        .filter_map(|(k, v)| string(&mut own, &at(loc, k.as_str()), v, 0, None).map(|s| (k.clone(), s)))
        .collect();
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    Some(out)
}

/// Python's repr of a list of strings, or of a dict of strings.
fn list_repr(items: &[&str]) -> String {
    format!("[{}]", items.iter().map(|s| py_repr(s)).collect::<Vec<_>>().join(", "))
}

fn dict_repr(pairs: &[(String, String)]) -> String {
    format!("{{{}}}", pairs.iter().map(|(k, v)| format!("{}: {}", py_repr(k), py_repr(v))).collect::<Vec<_>>().join(", "))
}

/// A whole `ProfileDef` at `loc`.
pub fn profile_def(errors: &mut ValidationErrors, loc: &Loc, value: &Value) -> Option<ProfileDef> {
    let obj = model(errors, loc, value)?;
    let mut own = ValidationErrors::default();
    let attributes = required(&mut own, loc, obj, "attributes")
        .and_then(|v| list(&mut own, &at(loc, "attributes"), v, 1, Some(MAX_ATTRIBUTES), attribute_def));
    let variants = required(&mut own, loc, obj, "variants")
        .and_then(|v| list(&mut own, &at(loc, "variants"), v, 1, Some(MAX_VARIANTS), assignment));
    let qualifiers = match obj.get("qualifiers") {
        None => Some(Vec::new()),
        Some(v) => list(&mut own, &at(loc, "qualifiers"), v, 0, Some(MAX_QUALIFIERS), qualifier_def),
    };
    if !own.is_empty() {
        errors.extend(own);
        return None;
    }
    let (attributes, variants, qualifiers) = (attributes?, variants?, qualifiers?);
    if let Err(message) = check_profile(&attributes, &variants, &qualifiers) {
        value_error(errors, loc, message);
        return None;
    }
    let variants = variants.into_iter().map(|pairs| pairs.into_iter().collect::<BTreeMap<_, _>>()).collect();
    Some(ProfileDef { attributes, variants, qualifiers })
}

fn check_profile(
    attributes: &[AttributeDef],
    variants: &[Vec<(String, String)>],
    qualifiers: &[QualifierDef],
) -> Result<(), String> {
    let attrs: HashMap<&str, HashSet<&str>> =
        attributes.iter().map(|a| (a.key.as_str(), a.values.iter().map(|v| v.key.as_str()).collect())).collect();
    if attrs.len() != attributes.len() {
        return Err("duplicate attribute keys".into());
    }
    let mut qualifier_keys = HashSet::new();
    if !qualifiers.iter().all(|q| qualifier_keys.insert(q.key.as_str())) {
        return Err("duplicate qualifier keys".into());
    }
    let mut clash: Vec<&str> = qualifier_keys.iter().copied().filter(|k| attrs.contains_key(k)).collect();
    clash.sort();
    if let Some(key) = clash.first() {
        return Err(format!("{} is both an attribute and a qualifier", py_repr(key)));
    }
    let mut names: Vec<&str> = attrs.keys().copied().collect();
    names.sort();
    let mut seen = HashSet::new();
    for pairs in variants {
        let set: HashSet<&str> = pairs.iter().map(|(k, _)| k.as_str()).collect();
        if set != names.iter().copied().collect() {
            return Err(format!("variant {} must set exactly: {}", dict_repr(pairs), list_repr(&names)));
        }
        for (attr, value) in pairs {
            if !attrs[attr.as_str()].contains(value.as_str()) {
                return Err(format!("{} is not a value of {}", py_repr(value), py_repr(attr)));
            }
        }
        let key = variant_key(&pairs.iter().cloned().collect());
        if !seen.insert(key.clone()) {
            return Err(format!("duplicate variant {key}"));
        }
    }
    Ok(())
}
