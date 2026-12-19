//! Variant profiles: what distinguishes one claimable release from another
//! (the Python core's `enc0re.variants`).
//!
//! A profile has attributes (resolution, dynamic range), each with a fixed list
//! of values, and an explicit list of enabled variants (one value per
//! attribute). Profiles are versioned and immutable; a change makes a new version.
//!
//! A variant's canonical key is its `attribute=value` pairs sorted by attribute
//! and joined with `|` (`dr=hdr|res=2160p`); `variant_key` is the only builder.
//! Qualifiers (cuts, extras; decision 0003) are optional attributes outside the
//! enumerated variants: a qualifier with a value joins the key like any
//! attribute, without one it's left out, so a plain variant's key never changes.

use std::collections::{BTreeMap, HashMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

/// Profile changes take this lock exclusively; claim creation takes it shared.
pub const PROFILE_LOCK_ID: i64 = 7_340_004;
pub const MAX_ATTRIBUTES: usize = 8;
pub const MAX_VARIANTS: usize = 64;
pub const MAX_QUALIFIERS: usize = 4;
pub const MAX_QUALIFIER_VALUES: usize = 64;
pub const MAX_ALIASES: usize = 16;
/// Custom values (typed in by members) per qualifier.
pub const MAX_CUSTOM_VALUES: i64 = 100;

/// `^[a-z0-9][a-z0-9-]{0,31}$`
pub fn is_slug(s: &str) -> bool {
    let mut chars = s.chars();
    matches!(chars.next(), Some('a'..='z' | '0'..='9'))
        && s.len() <= 32
        && chars.all(|c| matches!(c, 'a'..='z' | '0'..='9' | '-'))
}

/// How labels, aliases and release names are compared: lower case, apostrophes
/// dropped, every other run of punctuation or spaces one space.
/// "Director's.Cut" and "directors cut" are the same.
pub fn alias_words(text: &str) -> String {
    let lowered: String = text.to_lowercase().chars().filter(|c| *c != '\'' && *c != '\u{2019}').collect();
    let mut out = String::with_capacity(lowered.len());
    let mut gap = false;
    for c in lowered.chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() || c == '+' {
            if gap && !out.is_empty() {
                out.push(' ');
            }
            gap = false;
            out.push(c);
        } else {
            gap = true;
        }
    }
    out
}

fn chars(s: &str) -> usize {
    s.chars().count()
}

// ---------------------------------------------------------------- definition

/// One value of an attribute or a qualifier, found in release names by its
/// label or an alias, as whole words.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct ValueDef {
    pub key: String,
    pub label: String,
    #[serde(default)]
    pub aliases: Vec<String>,
    /// Attribute values only: other values of the same attribute this one also
    /// is ("Dolby Vision" carries "HDR10", its base layer).
    #[serde(default)]
    pub carries: Vec<String>,
}

impl ValueDef {
    pub fn new(key: &str, label: &str, aliases: &[&str]) -> Self {
        Self {
            key: key.into(),
            label: label.into(),
            aliases: aliases.iter().map(|a| (*a).to_owned()).collect(),
            carries: Vec::new(),
        }
    }

    pub fn spellings(&self) -> HashSet<String> {
        std::iter::once(&self.label)
            .chain(&self.aliases)
            .map(|a| alias_words(a))
            .filter(|s| !s.is_empty())
            .collect()
    }

    /// Check and normalize (trim and de-duplicate aliases and carries).
    fn validate(&mut self) -> Result<(), String> {
        if !is_slug(&self.key) {
            return Err(format!("{:?} is not a valid key", self.key));
        }
        if !(1..=40).contains(&chars(&self.label)) {
            return Err(format!("the label of {:?} must have 1 to 40 characters", self.key));
        }
        if self.aliases.len() > MAX_ALIASES {
            return Err(format!("{:?} has more than {MAX_ALIASES} aliases", self.key));
        }
        if self.carries.len() > 31 {
            return Err(format!("{:?} carries too many values", self.key));
        }
        let mut cleaned: Vec<String> = Vec::new();
        for alias in &self.aliases {
            let alias = alias.trim();
            if alias.is_empty() || chars(alias) > 60 || alias_words(alias).is_empty() {
                return Err(format!("aliases of {:?} must have 1 to 60 characters", self.key));
            }
            if !cleaned.iter().any(|c| c == alias) {
                cleaned.push(alias.to_owned());
            }
        }
        self.aliases = cleaned;
        let mut seen = HashSet::new();
        self.carries.retain(|c| seen.insert(c.clone()));
        Ok(())
    }
}

fn check_values(kind: &str, key: &str, values: &mut [ValueDef]) -> Result<(), String> {
    for value in values.iter_mut() {
        value.validate()?;
    }
    let mut keys = HashSet::new();
    if !values.iter().all(|v| keys.insert(v.key.as_str())) {
        return Err(format!("{kind} {key:?} has duplicate values"));
    }
    let mut owner: HashMap<String, &str> = HashMap::new();
    for value in values.iter() {
        let mut spellings: Vec<String> = value.spellings().into_iter().collect();
        spellings.sort();
        for spelling in spellings {
            let first = *owner.entry(spelling.clone()).or_insert(&value.key);
            if first != value.key {
                return Err(format!("{spelling:?} names both {first:?} and {:?}", value.key));
            }
        }
    }
    Ok(())
}

/// Every value key -> the keys it carries, directly or through another value.
pub fn carried(values: &[ValueDef]) -> Result<HashMap<String, HashSet<String>>, String> {
    let direct: HashMap<&str, &[String]> =
        values.iter().map(|v| (v.key.as_str(), v.carries.as_slice())).collect();
    let mut out: HashMap<String, HashSet<String>> = HashMap::new();

    fn walk<'a>(
        key: &'a str,
        path: &mut Vec<&'a str>,
        direct: &HashMap<&'a str, &'a [String]>,
        out: &mut HashMap<String, HashSet<String>>,
    ) -> Result<HashSet<String>, String> {
        if let Some(found) = out.get(key) {
            return Ok(found.clone());
        }
        if path.contains(&key) {
            return Err(format!("{} carries itself through {}", py_repr(key), path.join(" -> ")));
        }
        let mut found = HashSet::new();
        path.push(key);
        for c in direct.get(key).copied().unwrap_or_default() {
            found.insert(c.clone());
            found.extend(walk(c, path, direct, out)?);
        }
        path.pop();
        out.insert(key.to_owned(), found.clone());
        Ok(found)
    }

    for value in values {
        walk(&value.key, &mut Vec::new(), &direct, &mut out)?;
    }
    Ok(out)
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct AttributeDef {
    pub key: String,
    pub label: String,
    pub values: Vec<ValueDef>,
    /// Used when re-keying from an older profile that lacked this attribute,
    /// and by matching when a release name names no value.
    #[serde(default)]
    pub default: Option<String>,
}

impl AttributeDef {
    fn validate(&mut self) -> Result<(), String> {
        if !is_slug(&self.key) {
            return Err(format!("{:?} is not a valid key", self.key));
        }
        if !(1..=40).contains(&chars(&self.label)) {
            return Err(format!("the label of {:?} must have 1 to 40 characters", self.key));
        }
        if !(1..=32).contains(&self.values.len()) {
            return Err(format!("attribute {:?} must have 1 to 32 values", self.key));
        }
        check_values("attribute", &self.key, &mut self.values)?;
        let keys: HashSet<&str> = self.values.iter().map(|v| v.key.as_str()).collect();
        for value in &self.values {
            for c in &value.carries {
                if *c == value.key || !keys.contains(c.as_str()) {
                    return Err(format!(
                        "{:?} can only carry other values of {:?}, not {c:?}",
                        value.key, self.key
                    ));
                }
            }
        }
        carried(&self.values)?;
        if let Some(default) = &self.default {
            if !keys.contains(default.as_str()) {
                return Err(format!("default of {:?} must be one of its values", self.key));
            }
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct QualifierDef {
    pub key: String,
    pub label: String,
    pub values: Vec<ValueDef>,
}

impl QualifierDef {
    fn validate(&mut self) -> Result<(), String> {
        if !is_slug(&self.key) {
            return Err(format!("{:?} is not a valid key", self.key));
        }
        if !(1..=40).contains(&chars(&self.label)) {
            return Err(format!("the label of {:?} must have 1 to 40 characters", self.key));
        }
        if !(1..=MAX_QUALIFIER_VALUES).contains(&self.values.len()) {
            return Err(format!("qualifier {:?} must have 1 to {MAX_QUALIFIER_VALUES} values", self.key));
        }
        check_values("qualifier", &self.key, &mut self.values)?;
        if self.values.iter().any(|v| !v.carries.is_empty()) {
            return Err(format!("values of qualifier {:?} can't carry other values", self.key));
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
pub struct ProfileDef {
    pub attributes: Vec<AttributeDef>,
    /// Each variant assigns exactly one value to every attribute.
    pub variants: Vec<BTreeMap<String, String>>,
    /// Optional on any variant, never enumerated (decision 0003).
    #[serde(default)]
    pub qualifiers: Vec<QualifierDef>,
}

impl ProfileDef {
    /// Parse and validate, as pydantic's `ProfileDef.model_validate` does.
    pub fn from_value(value: &Value) -> Result<Self, String> {
        let mut def: ProfileDef = serde_json::from_value(value.clone()).map_err(|e| e.to_string())?;
        def.validate()?;
        Ok(def)
    }

    pub fn validate(&mut self) -> Result<(), String> {
        if !(1..=MAX_ATTRIBUTES).contains(&self.attributes.len()) {
            return Err(format!("a profile needs 1 to {MAX_ATTRIBUTES} attributes"));
        }
        if !(1..=MAX_VARIANTS).contains(&self.variants.len()) {
            return Err(format!("a profile needs 1 to {MAX_VARIANTS} variants"));
        }
        if self.qualifiers.len() > MAX_QUALIFIERS {
            return Err(format!("a profile has at most {MAX_QUALIFIERS} qualifiers"));
        }
        for attribute in &mut self.attributes {
            attribute.validate()?;
        }
        for qualifier in &mut self.qualifiers {
            qualifier.validate()?;
        }
        let attrs: HashMap<&str, HashSet<&str>> = self
            .attributes
            .iter()
            .map(|a| (a.key.as_str(), a.values.iter().map(|v| v.key.as_str()).collect()))
            .collect();
        if attrs.len() != self.attributes.len() {
            return Err("duplicate attribute keys".into());
        }
        let mut qualifier_keys = HashSet::new();
        if !self.qualifiers.iter().all(|q| qualifier_keys.insert(q.key.as_str())) {
            return Err("duplicate qualifier keys".into());
        }
        let mut clash: Vec<&&str> = qualifier_keys.iter().filter(|k| attrs.contains_key(**k)).collect();
        clash.sort();
        if let Some(key) = clash.first() {
            return Err(format!("{key:?} is both an attribute and a qualifier"));
        }
        let mut attr_names: Vec<&str> = attrs.keys().copied().collect();
        attr_names.sort();
        let mut seen = HashSet::new();
        for variant in &self.variants {
            let set: HashSet<&str> = variant.keys().map(String::as_str).collect();
            if set != attr_names.iter().copied().collect() {
                return Err(format!("variant {variant:?} must set exactly: {attr_names:?}"));
            }
            for (attr, value) in variant {
                if !attrs[attr.as_str()].contains(value.as_str()) {
                    return Err(format!("{value:?} is not a value of {attr:?}"));
                }
            }
            if !seen.insert(variant_key(variant)) {
                return Err(format!("duplicate variant {}", variant_key(variant)));
            }
        }
        Ok(())
    }

    pub fn to_value(&self) -> Value {
        serde_json::to_value(self).expect("a profile serializes")
    }
}

// ---------------------------------------------------------------- keys

pub fn variant_key(assignment: &BTreeMap<String, String>) -> String {
    assignment.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("|")
}

fn pair_part_ok(s: &str) -> bool {
    let mut chars = s.chars();
    matches!(chars.next(), Some('a'..='z' | '0'..='9')) && chars.all(|c| matches!(c, 'a'..='z' | '0'..='9' | '-'))
}

/// `attr=value|attr=value` into a map; None when malformed.
pub fn parse_key(key: &str) -> Option<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    for part in key.split('|') {
        let (k, v) = part.split_once('=')?;
        if !pair_part_ok(k) || !pair_part_ok(v) {
            return None;
        }
        out.insert(k.to_owned(), v.to_owned());
    }
    Some(out)
}

/// A base variant's key with qualifier values added (None or "" adds nothing).
pub fn with_qualifiers(key: &str, qualifiers: &BTreeMap<String, Option<String>>) -> Result<String, String> {
    let mut assignment = parse_key(key).ok_or_else(|| format!("malformed variant key {key:?}"))?;
    for (attr, value) in qualifiers {
        if let Some(value) = value.as_deref().filter(|v| !v.is_empty()) {
            if assignment.contains_key(attr) {
                return Err(format!("{attr:?} is already part of {key:?}"));
            }
            assignment.insert(attr.clone(), value.to_owned());
        }
    }
    Ok(variant_key(&assignment))
}

// ---------------------------------------------------------------- presets

fn qualifier(key: &str, label: &str, values: Vec<ValueDef>) -> QualifierDef {
    QualifierDef { key: key.into(), label: label.into(), values }
}

/// The preset lists a manager can add in Settings → Variants: guessit's
/// editions plus Open Matte. Keys `cut` and `extra` are the release source
/// contract's evidence fields of the same name.
pub fn qualifier_presets() -> Vec<QualifierDef> {
    let v = ValueDef::new;
    vec![
        qualifier(
            "cut",
            "Cut",
            vec![
                v("theatrical", "Theatrical", &["Theatrical Cut", "Theatrical Edition"]),
                v("extended", "Extended", &["Extended Cut", "Extended Edition"]),
                v("directors", "Director's Cut", &["Directors Edition", "Director's Edition"]),
                v("directors-definitive", "Director's Definitive Cut", &[]),
                v("alternative", "Alternative Cut", &["Alternate Cut"]),
                v("unrated", "Unrated", &[]),
                v("uncut", "Uncut", &[]),
                v("uncensored", "Uncensored", &[]),
                v("ultimate", "Ultimate Edition", &["Ultimate Cut"]),
                v("special", "Special Edition", &[]),
                v("collectors", "Collector's Edition", &["Collector Edition"]),
                v("deluxe", "Deluxe Edition", &[]),
                v("limited", "Limited Edition", &[]),
                v("criterion", "Criterion", &["Criterion Collection"]),
                v("festival", "Festival Cut", &["Festival Edition"]),
                v("fan", "Fan Edit", &["Fan Edition"]),
            ],
        ),
        qualifier(
            "extra",
            "Extra",
            vec![
                v("imax", "IMAX", &["IMAX Edition"]),
                v("open-matte", "Open Matte", &[]),
                v("remastered", "Remastered", &["Remaster"]),
                v("restored", "Restored", &[]),
            ],
        ),
    ]
}

/// Attributes a manager can add with one click; keys the default parser reports.
pub fn attribute_presets() -> Vec<AttributeDef> {
    let v = |key: &str, label: &str| ValueDef::new(key, label, &[]);
    let carries = |key: &str, label: &str| ValueDef { carries: vec!["hdr".into()], ..v(key, label) };
    vec![
        AttributeDef {
            key: "res".into(),
            label: "Resolution".into(),
            values: vec![v("720p", "720p"), v("1080p", "1080p"), v("2160p", "2160p")],
            default: None,
        },
        AttributeDef {
            key: "dr".into(),
            label: "Dynamic Range".into(),
            values: vec![
                v("sdr", "SDR"),
                v("hdr", "HDR10"),
                carries("hdr10plus", "HDR10+"),
                carries("dv", "Dolby Vision"),
                v("hlg", "HLG"),
            ],
            default: Some("sdr".into()),
        },
    ]
}

pub fn default_profile() -> ProfileDef {
    let v = |key: &str| ValueDef::new(key, key, &[]);
    ProfileDef {
        attributes: vec![AttributeDef {
            key: "res".into(),
            label: "Resolution".into(),
            values: vec![v("1080p"), v("2160p")],
            default: None,
        }],
        variants: ["1080p", "2160p"]
            .iter()
            .map(|r| BTreeMap::from([("res".to_owned(), (*r).to_owned())]))
            .collect(),
        qualifiers: Vec::new(),
    }
}

// ---------------------------------------------------------------- loaded profile

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Variant {
    pub key: String,
    pub label: String,
    #[serde(skip)]
    pub assignment: BTreeMap<String, String>,
}

/// One attribute or qualifier a variant key names, with the labels people see.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct KeyPart {
    pub key: String,
    pub label: String,
    pub value: String,
    pub value_label: String,
}

#[derive(Clone, Debug, FromRow)]
pub struct CustomQualifierValue {
    pub id: i64,
    pub qualifier_key: String,
    pub value_key: String,
    pub label: String,
    pub aliases: sqlx::types::Json<Vec<String>>,
}

#[derive(Clone, Debug)]
pub struct Profile {
    pub version: i32,
    /// With the custom values merged in (see `custom`).
    pub definition: ProfileDef,
    pub variants: Vec<Variant>,
    /// (qualifier key, value key) of the values members typed in.
    pub custom: HashSet<(String, String)>,
}

impl Profile {
    pub fn build(version: i32, definition: ProfileDef, custom_values: &[CustomQualifierValue]) -> Self {
        let (definition, custom) = merge_custom_values(definition, custom_values);
        let labels: HashMap<&str, HashMap<&str, &str>> = definition
            .attributes
            .iter()
            .map(|a| (a.key.as_str(), a.values.iter().map(|v| (v.key.as_str(), v.label.as_str())).collect()))
            .collect();
        let variants = definition
            .variants
            .iter()
            .map(|v| Variant {
                key: variant_key(v),
                // Attribute order as the manager defined it, e.g. "2160p · HDR".
                label: definition
                    .attributes
                    .iter()
                    .map(|a| labels[a.key.as_str()][v[&a.key].as_str()])
                    .collect::<Vec<_>>()
                    .join(" · "),
                assignment: v.clone(),
            })
            .collect();
        Self { version, definition, variants, custom }
    }

    /// The definition without custom values: what a manager edits and saves.
    pub fn base_definition(&self) -> ProfileDef {
        let mut def = self.definition.clone();
        for q in &mut def.qualifiers {
            let key = q.key.clone();
            q.values.retain(|v| !self.custom.contains(&(key.clone(), v.key.clone())));
        }
        def
    }

    /// Base variants' keys (no qualifiers).
    pub fn keys(&self) -> HashSet<&str> {
        self.variants.iter().map(|v| v.key.as_str()).collect()
    }

    pub fn has_key(&self, key: &str) -> bool {
        self.variants.iter().any(|v| v.key == key)
    }

    pub fn qualifier(&self, key: &str) -> Option<&QualifierDef> {
        self.definition.qualifiers.iter().find(|q| q.key == key)
    }

    /// (base variant key, qualifier values), or None if the key doesn't fit.
    pub fn split(&self, key: &str) -> Option<(String, BTreeMap<String, String>)> {
        let assignment = parse_key(key)?;
        let base_attrs: HashSet<&str> = self.definition.attributes.iter().map(|a| a.key.as_str()).collect();
        let base: BTreeMap<String, String> =
            assignment.iter().filter(|(k, _)| base_attrs.contains(k.as_str())).map(|(k, v)| (k.clone(), v.clone())).collect();
        if base.len() != base_attrs.len() || !self.has_key(&variant_key(&base)) {
            return None;
        }
        let qualifiers: BTreeMap<String, String> =
            assignment.into_iter().filter(|(k, _)| !base_attrs.contains(k.as_str())).collect();
        for (attr, value) in &qualifiers {
            let q = self.qualifier(attr)?;
            if !q.values.iter().any(|v| v.key == *value) {
                return None;
            }
        }
        Some((variant_key(&base), qualifiers))
    }

    /// (attributes, qualifiers) a key names, each in the profile's order. What
    /// the profile doesn't know is listed last among the attributes, with its
    /// raw key and value as labels. A key that doesn't parse gives two empty lists.
    pub fn describe(&self, key: &str) -> (Vec<KeyPart>, Vec<KeyPart>) {
        let Some(assignment) = parse_key(key) else {
            return (Vec::new(), Vec::new());
        };
        let part = |attr_key: &str, label: &str, values: &[ValueDef]| {
            let value = assignment[attr_key].clone();
            let value_label = values.iter().find(|v| v.key == value).map_or(value.clone(), |v| v.label.clone());
            KeyPart { key: attr_key.into(), label: label.into(), value, value_label }
        };
        let mut attributes: Vec<KeyPart> = self
            .definition
            .attributes
            .iter()
            .filter(|a| assignment.contains_key(&a.key))
            .map(|a| part(&a.key, &a.label, &a.values))
            .collect();
        let qualifiers: Vec<KeyPart> = self
            .definition
            .qualifiers
            .iter()
            .filter(|q| assignment.contains_key(&q.key))
            .map(|q| part(&q.key, &q.label, &q.values))
            .collect();
        let known: HashSet<String> = attributes.iter().chain(&qualifiers).map(|p| p.key.clone()).collect();
        attributes.extend(assignment.iter().filter(|(k, _)| !known.contains(*k)).map(|(k, v)| KeyPart {
            key: k.clone(),
            label: k.clone(),
            value: v.clone(),
            value_label: v.clone(),
        }));
        (attributes, qualifiers)
    }

    pub fn claimable(&self, key: &str) -> bool {
        self.split(key).is_some()
    }

    /// "2160p · DV · Director's Cut"; None for a key that doesn't fit.
    pub fn label(&self, key: &str) -> Option<String> {
        let (base, qualifiers) = self.split(key)?;
        let mut label = self.variants.iter().find(|v| v.key == base)?.label.clone();
        for q in &self.definition.qualifiers {
            if let Some(value) = qualifiers.get(&q.key) {
                if let Some(v) = q.values.iter().find(|v| v.key == *value) {
                    label.push_str(" · ");
                    label.push_str(&v.label);
                }
            }
        }
        Some(label)
    }

    pub fn label_or_key(&self, key: &str) -> String {
        self.label(key).unwrap_or_else(|| key.to_owned())
    }

    /// Map a key from any profile onto this one, or None if it doesn't fit. An
    /// old attribute this profile doesn't know is dropped, unless it is in
    /// `keep` (the old profile's qualifiers, which must survive).
    pub fn project(&self, key: &str, keep: &HashSet<String>) -> Option<String> {
        let old = parse_key(key)?;
        let mut new = BTreeMap::new();
        for attr in &self.definition.attributes {
            let value = old.get(&attr.key).cloned().or_else(|| attr.default.clone())?;
            new.insert(attr.key.clone(), value);
        }
        for (attr, value) in &old {
            if new.contains_key(attr) {
                continue;
            }
            if self.qualifier(attr).is_some() {
                new.insert(attr.clone(), value.clone());
            } else if keep.contains(attr) {
                return None;
            }
        }
        let candidate = variant_key(&new);
        self.claimable(&candidate).then_some(candidate)
    }

    pub fn qualifier_keys(&self) -> HashSet<String> {
        self.definition.qualifiers.iter().map(|q| q.key.clone()).collect()
    }
}

/// The definition with members' custom values added to their qualifiers. A
/// custom value is skipped when its qualifier is gone, or when the profile has
/// since taken its key or one of its spellings.
pub fn merge_custom_values(
    mut definition: ProfileDef,
    rows: &[CustomQualifierValue],
) -> (ProfileDef, HashSet<(String, String)>) {
    let mut merged = HashSet::new();
    if rows.is_empty() {
        return (definition, merged);
    }
    for q in &mut definition.qualifiers {
        let mut taken_keys: HashSet<String> = q.values.iter().map(|v| v.key.clone()).collect();
        let mut taken: HashSet<String> = q.values.iter().flat_map(ValueDef::spellings).collect();
        let mut mine: Vec<&CustomQualifierValue> = rows.iter().filter(|r| r.qualifier_key == q.key).collect();
        mine.sort_by_key(|r| r.id);
        for row in mine {
            let value = ValueDef {
                key: row.value_key.clone(),
                label: row.label.clone(),
                aliases: row.aliases.0.clone(),
                carries: Vec::new(),
            };
            let spellings = value.spellings();
            if taken_keys.contains(&value.key) || !spellings.is_disjoint(&taken) {
                continue;
            }
            taken_keys.insert(value.key.clone());
            taken.extend(spellings);
            merged.insert((q.key.clone(), value.key.clone()));
            q.values.push(value);
        }
    }
    (definition, merged)
}

pub async fn custom_values(db: &mut PgConnection) -> sqlx::Result<Vec<CustomQualifierValue>> {
    sqlx::query_as(
        "SELECT id, qualifier_key, value_key, label, aliases FROM custom_qualifier_value ORDER BY id",
    )
    .fetch_all(db)
    .await
}

pub async fn current_profile(db: &mut PgConnection) -> sqlx::Result<Profile> {
    let row: Option<(i32, Value)> =
        sqlx::query_as("SELECT version, definition FROM variant_profile ORDER BY version DESC LIMIT 1")
            .fetch_optional(&mut *db)
            .await?;
    let custom = custom_values(db).await?;
    Ok(match row {
        // Migrations seed version 1; this only guards a broken install.
        None => Profile::build(0, default_profile(), &custom),
        Some((version, definition)) => {
            let definition = ProfileDef::from_value(&definition)
                .map_err(|e| sqlx::Error::Decode(format!("stored variant profile: {e}").into()))?;
            Profile::build(version, definition, &custom)
        }
    })
}

// ---------------------------------------------------------------- custom values

/// A value key from its label: "Redux (2024)" -> "redux-2024".
pub fn value_slug(label: &str) -> String {
    let words = alias_words(label).replace('+', "plus");
    let mut slug = String::new();
    let mut gap = false;
    for c in words.chars() {
        if c.is_ascii_lowercase() || c.is_ascii_digit() {
            if gap && !slug.is_empty() {
                slug.push('-');
            }
            gap = false;
            slug.push(c);
        } else {
            gap = true;
        }
    }
    let cut: String = slug.chars().take(32).collect();
    cut.trim_matches('-').to_owned()
}

/// Why a custom value was refused: (HTTP status, message).
pub type CustomValueError = (u16, String);

/// Add a value a member typed in to a qualifier: (value, created). A label that
/// already is a spelling of a value returns that value instead.
pub async fn add_custom_value(
    db: &mut PgConnection,
    qualifier_key: &str,
    label: &str,
    aliases: &[String],
    user_id: Option<i64>,
) -> Result<Result<(ValueDef, bool), CustomValueError>, sqlx::Error> {
    let profile = current_profile(db).await?;
    let Some(qualifier) = profile.qualifier(qualifier_key) else {
        return Ok(Err((404, "Unknown qualifier.".into())));
    };
    let key = value_slug(label);
    if key.is_empty() || !is_slug(&key) {
        return Ok(Err((422, "Use letters or digits in the name.".into())));
    }
    let mut value = ValueDef { key: key.clone(), label: label.trim().to_owned(), aliases: aliases.to_vec(), carries: Vec::new() };
    if value.validate().is_err() {
        return Ok(Err((422, "Use a name of 1 to 40 characters.".into())));
    }
    let owners: HashMap<String, &ValueDef> =
        qualifier.values.iter().flat_map(|v| v.spellings().into_iter().map(move |s| (s, v))).collect();
    if let Some(same) = owners.get(&alias_words(&value.label)) {
        return Ok(Ok(((*same).clone(), false)));
    }
    let mut spellings: Vec<String> = value.spellings().into_iter().collect();
    spellings.sort();
    for spelling in &spellings {
        if let Some(owner) = owners.get(spelling) {
            return Ok(Err((409, format!("{} is already a spelling of {}.", py_repr(spelling), py_repr(&owner.label)))));
        }
    }
    if qualifier.values.iter().any(|v| v.key == key) {
        return Ok(Err((409, "Pick a different name; that one is too close to another.".into())));
    }
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM custom_qualifier_value WHERE qualifier_key = $1")
        .bind(qualifier_key)
        .fetch_one(&mut *db)
        .await?;
    if count >= MAX_CUSTOM_VALUES {
        return Ok(Err((409, "This list has too many custom values. Ask a manager.".into())));
    }
    // A savepoint: another member may have added the same key a moment ago.
    sqlx::query("SAVEPOINT custom_value").execute(&mut *db).await?;
    let inserted = sqlx::query(
        "INSERT INTO custom_qualifier_value (qualifier_key, value_key, label, aliases, created_by_id) \
         VALUES ($1, $2, $3, $4, $5)",
    )
    .bind(qualifier_key)
    .bind(&key)
    .bind(&value.label)
    .bind(sqlx::types::Json(&value.aliases))
    .bind(user_id)
    .execute(&mut *db)
    .await;
    match inserted {
        Ok(_) => {
            sqlx::query("RELEASE SAVEPOINT custom_value").execute(&mut *db).await?;
            Ok(Ok((value, true)))
        }
        Err(sqlx::Error::Database(e)) if e.is_unique_violation() => {
            sqlx::query("ROLLBACK TO SAVEPOINT custom_value").execute(&mut *db).await?;
            Ok(Err((409, "Pick a different name; that one is too close.".into())))
        }
        Err(e) => Err(e),
    }
}

/// Python's `repr()` of a string, as the Python core's messages show it.
pub fn py_repr(s: &str) -> String {
    if s.contains('\'') && !s.contains('"') {
        format!("\"{s}\"")
    } else {
        format!("'{}'", s.replace('\\', "\\\\").replace('\'', "\\'"))
    }
}

// ---------------------------------------------------------------- changing the profile

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct ReviewItem {
    pub claim_id: i64,
    pub variant_key: String,
    /// "collision" or "not_in_profile".
    pub reason: &'static str,
    pub proposed_key: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize)]
pub struct ProfileChange {
    pub version: i32,
    pub rekeyed_claims: usize,
    pub rekeyed_releases: usize,
    pub review: Vec<ReviewItem>,
}

#[derive(FromRow)]
struct ActiveClaim {
    id: i64,
    media_type: String,
    tmdb_id: i64,
    season_number: Option<i32>,
    variant_key: String,
}

type Unit = (String, i64, Option<i32>, String);

/// Make a new profile version and re-key active claims and releases. Claims
/// that would collide, or no longer fit, keep their old key and are listed for
/// review. With `dry_run`, computes the report and changes nothing.
pub async fn apply_profile(
    db: &mut PgConnection,
    definition: &ProfileDef,
    actor_id: Option<i64>,
    dry_run: bool,
) -> sqlx::Result<ProfileChange> {
    sqlx::query("SELECT pg_advisory_xact_lock($1)").bind(PROFILE_LOCK_ID).execute(&mut *db).await?;
    let current = current_profile(db).await?;
    let custom = custom_values(db).await?;
    let new = Profile::build(current.version + 1, definition.clone(), &custom);
    let mut change = ProfileChange { version: new.version, ..Default::default() };

    let claims: Vec<ActiveClaim> = sqlx::query_as(
        "SELECT id, media_type, tmdb_id, season_number, variant_key FROM claim \
         WHERE state = 'active' ORDER BY id",
    )
    .fetch_all(&mut *db)
    .await?;

    let keep = current.qualifier_keys();
    let mut targets: BTreeMap<i64, String> = BTreeMap::new();
    let mut by_unit: BTreeMap<Unit, Vec<i64>> = BTreeMap::new();
    for c in &claims {
        let Some(proposed) = new.project(&c.variant_key, &keep) else {
            change.review.push(ReviewItem {
                claim_id: c.id,
                variant_key: c.variant_key.clone(),
                reason: "not_in_profile",
                proposed_key: None,
            });
            continue;
        };
        by_unit.entry((c.media_type.clone(), c.tmdb_id, c.season_number, proposed.clone())).or_default().push(c.id);
        targets.insert(c.id, proposed);
    }
    let old_key = |id: i64| claims.iter().find(|c| c.id == id).map(|c| c.variant_key.clone()).unwrap_or_default();

    // Several active claims landing on one unit of work: none of them moves.
    for ids in by_unit.values().filter(|ids| ids.len() > 1) {
        for id in ids {
            let proposed = targets.remove(id);
            change.review.push(ReviewItem { claim_id: *id, variant_key: old_key(*id), reason: "collision", proposed_key: proposed });
        }
    }

    // A claim that stays on its old key still occupies it, so another claim may
    // not move onto it. Blocking one can block another: repeat until stable.
    loop {
        let stuck: HashSet<Unit> = claims
            .iter()
            .filter(|c| !targets.contains_key(&c.id))
            .map(|c| (c.media_type.clone(), c.tmdb_id, c.season_number, c.variant_key.clone()))
            .collect();
        let blocked: Vec<i64> = claims
            .iter()
            .filter(|c| {
                targets.get(&c.id).is_some_and(|t| {
                    *t != c.variant_key && stuck.contains(&(c.media_type.clone(), c.tmdb_id, c.season_number, t.clone()))
                })
            })
            .map(|c| c.id)
            .collect();
        if blocked.is_empty() {
            break;
        }
        for id in blocked {
            let proposed = targets.remove(&id);
            change.review.push(ReviewItem { claim_id: id, variant_key: old_key(id), reason: "collision", proposed_key: proposed });
        }
    }

    let moving: BTreeMap<i64, String> = targets;
    change.rekeyed_claims = claims.iter().filter(|c| moving.get(&c.id).is_some_and(|k| *k != c.variant_key)).count();

    let releases: Vec<(i64, String)> = sqlx::query_as("SELECT id, variant_key FROM release").fetch_all(&mut *db).await?;
    let release_moves: Vec<(i64, String)> = releases
        .into_iter()
        .filter_map(|(id, key)| new.project(&key, &keep).filter(|p| *p != key).map(|p| (id, p)))
        .collect();
    change.rekeyed_releases = release_moves.len();
    change.review.sort_by_key(|item| item.claim_id);

    if dry_run {
        return Ok(change);
    }

    sqlx::query("INSERT INTO variant_profile (version, definition, created_by_id) VALUES ($1, $2, $3)")
        .bind(new.version)
        .bind(definition.to_value())
        .bind(actor_id)
        .execute(&mut *db)
        .await?;
    if !moving.is_empty() {
        // Two phases so a swap between claims never trips the unique index mid-update.
        let ids: Vec<i64> = moving.keys().copied().collect();
        let keys: Vec<String> = moving.values().cloned().collect();
        sqlx::query("UPDATE claim SET variant_key = '~rekey~' || id::text WHERE id = ANY($1)")
            .bind(&ids)
            .execute(&mut *db)
            .await?;
        sqlx::query(
            "UPDATE claim SET variant_key = m.key, profile_version = $3 \
             FROM unnest($1::bigint[], $2::text[]) AS m(id, key) WHERE claim.id = m.id",
        )
        .bind(&ids)
        .bind(&keys)
        .bind(new.version)
        .execute(&mut *db)
        .await?;
    }
    if !release_moves.is_empty() {
        let (ids, keys): (Vec<i64>, Vec<String>) = release_moves.into_iter().unzip();
        sqlx::query(
            "UPDATE release SET variant_key = m.key \
             FROM unnest($1::bigint[], $2::text[]) AS m(id, key) WHERE release.id = m.id",
        )
        .bind(&ids)
        .bind(&keys)
        .execute(&mut *db)
        .await?;
    }
    Ok(change)
}

/// Active claims whose key is not a variant of the current profile.
pub async fn review_items(db: &mut PgConnection) -> sqlx::Result<Vec<ReviewItem>> {
    let profile = current_profile(db).await?;
    let rows: Vec<(i64, String)> =
        sqlx::query_as("SELECT id, variant_key FROM claim WHERE state = 'active' ORDER BY id")
            .fetch_all(db)
            .await?;
    let none = HashSet::new();
    Ok(rows
        .into_iter()
        .filter(|(_, key)| !profile.claimable(key))
        .map(|(id, key)| {
            let proposed = profile.project(&key, &none);
            ReviewItem {
                claim_id: id,
                reason: if proposed.is_some() { "collision" } else { "not_in_profile" },
                variant_key: key,
                proposed_key: proposed,
            }
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn res() -> Value {
        json!({"key": "res", "label": "Resolution",
               "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}]})
    }

    fn dr() -> Value {
        json!({"key": "dr", "label": "Dynamic range",
               "values": [{"key": "sdr", "label": "SDR"}, {"key": "hdr", "label": "HDR"}, {"key": "dv", "label": "DV"}],
               "default": "sdr"})
    }

    fn res_dr() -> ProfileDef {
        ProfileDef::from_value(&json!({
            "attributes": [res(), dr()],
            "variants": [{"res": "1080p", "dr": "sdr"}, {"res": "2160p", "dr": "sdr"},
                         {"res": "2160p", "dr": "hdr"}, {"res": "2160p", "dr": "dv"}]
        }))
        .unwrap()
    }

    fn map(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs.iter().map(|(k, v)| ((*k).to_owned(), (*v).to_owned())).collect()
    }

    #[test]
    fn variant_key_is_canonical() {
        assert_eq!(variant_key(&map(&[("res", "2160p"), ("dr", "hdr")])), "dr=hdr|res=2160p");
        assert_eq!(parse_key("dr=hdr|res=2160p"), Some(map(&[("dr", "hdr"), ("res", "2160p")])));
        assert_eq!(parse_key("res=2160p|garbage"), None);
        assert_eq!(parse_key("Res=1080p"), None);
    }

    #[test]
    fn invalid_profiles_are_rejected() {
        let mut bad_default = dr();
        bad_default["default"] = json!("hlg");
        let mut bad_slug = res();
        bad_slug["key"] = json!("Res!");
        for bad in [
            json!({"attributes": [res()], "variants": [{"res": "720p"}]}),
            json!({"attributes": [res(), dr()], "variants": [{"res": "1080p"}]}),
            json!({"attributes": [res()], "variants": [{"res": "1080p"}, {"res": "1080p"}]}),
            json!({"attributes": [res(), res()], "variants": [{"res": "1080p"}]}),
            json!({"attributes": [bad_default], "variants": [{"dr": "sdr"}]}),
            json!({"attributes": [bad_slug], "variants": [{"Res!": "1080p"}]}),
            json!({"attributes": [res()], "variants": []}),
        ] {
            assert!(ProfileDef::from_value(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn projection_uses_attribute_defaults() {
        let none = HashSet::new();
        let p = Profile::build(2, res_dr(), &[]);
        assert_eq!(p.project("res=1080p", &none).as_deref(), Some("dr=sdr|res=1080p"));
        assert_eq!(p.project("dr=hdr|res=1080p", &none), None);
        assert_eq!(p.project("nonsense", &none), None);
        let labels: Vec<&str> = p.variants.iter().map(|v| v.label.as_str()).take(2).collect();
        assert_eq!(labels, ["1080p · SDR", "2160p · SDR"]);
        let back = Profile::build(3, default_profile(), &[]);
        assert_eq!(back.project("dr=dv|res=2160p", &none).as_deref(), Some("res=2160p"));
    }

    #[test]
    fn qualifiers_keys_labels_and_claimability() {
        let mut def = res_dr();
        def.qualifiers = qualifier_presets();
        def.validate().unwrap();
        let p = Profile::build(1, def, &[]);
        assert!(p.claimable("cut=directors|dr=dv|res=2160p"));
        assert!(!p.claimable("cut=nope|dr=dv|res=2160p"));
        assert!(!p.claimable("dr=dv|res=1080p"));
        assert_eq!(p.label("cut=directors|dr=dv|res=2160p").as_deref(), Some("2160p · DV · Director's Cut"));
        assert_eq!(p.label_or_key("x=y"), "x=y");
        let (attrs, quals) = p.describe("cut=directors|dr=dv|odd=1|res=2160p");
        assert_eq!(attrs.iter().map(|a| a.key.as_str()).collect::<Vec<_>>(), ["res", "dr", "odd"]);
        assert_eq!(quals[0].value_label, "Director's Cut");
        let quals = BTreeMap::from([("cut".to_owned(), Some("extended".to_owned())), ("extra".to_owned(), None)]);
        assert_eq!(with_qualifiers("res=2160p", &quals).unwrap(), "cut=extended|res=2160p");
        // Dropping a qualifier the old profile had sends the key to review.
        let plain = Profile::build(2, res_dr(), &[]);
        let keep: HashSet<String> = ["cut".to_owned()].into();
        assert_eq!(plain.project("cut=directors|dr=dv|res=2160p", &keep), None);
    }

    #[test]
    fn presets_validate_and_spellings_name_one_value() {
        let mut def = res_dr();
        def.attributes = attribute_presets();
        def.variants = vec![map(&[("res", "1080p"), ("dr", "sdr")])];
        def.qualifiers = qualifier_presets();
        def.validate().unwrap();
        let carried = carried(&def.attributes[1].values).unwrap();
        assert!(carried["dv"].contains("hdr"));
        let mut clash = res_dr();
        clash.attributes[0].values[1].aliases = vec!["1080P".into()];
        assert!(clash.validate().unwrap_err().contains("names both"));
    }

    #[test]
    fn carry_cycles_are_refused() {
        let mut def = res_dr();
        def.attributes[1].values[1].carries = vec!["dv".into()];
        def.attributes[1].values[2].carries = vec!["hdr".into()];
        assert!(def.validate().unwrap_err().contains("carries itself"));
    }

    #[test]
    fn words_and_slugs() {
        assert_eq!(alias_words("Director's.Cut"), "directors cut");
        assert_eq!(alias_words("  HDR10+ / DV "), "hdr10+ dv");
        assert_eq!(value_slug("Redux (2024)"), "redux-2024");
        assert_eq!(value_slug("HDR10+"), "hdr10plus");
        assert_eq!(value_slug("!!!"), "");
        assert_eq!(py_repr("redux"), "'redux'");
        assert_eq!(py_repr("director's cut"), "\"director's cut\"");
    }

    #[test]
    fn stored_definition_round_trips() {
        let stored = json!({"variants": [{"res": "1080p"}, {"res": "2160p"}],
            "attributes": [{"key": "res", "label": "Resolution",
                "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
                "default": null}]});
        let def = ProfileDef::from_value(&stored).unwrap();
        assert_eq!(def, default_profile_with_labels());
        assert_eq!(def.to_value()["qualifiers"], json!([]));
        assert_eq!(def.to_value()["attributes"][0]["values"][0]["aliases"], json!([]));
    }

    fn default_profile_with_labels() -> ProfileDef {
        default_profile()
    }

    #[test]
    fn custom_values_merge_unless_taken() {
        let mut def = res_dr();
        def.qualifiers = qualifier_presets();
        let row = |id, key: &str, label: &str| CustomQualifierValue {
            id,
            qualifier_key: "cut".into(),
            value_key: key.into(),
            label: label.into(),
            aliases: sqlx::types::Json(vec![]),
        };
        let rows = [row(1, "redux", "Redux"), row(2, "uncut2", "Uncut"), row(3, "redux", "Redux again")];
        let (merged, custom) = merge_custom_values(def, &rows);
        assert_eq!(custom, HashSet::from([("cut".to_owned(), "redux".to_owned())]));
        assert!(merged.qualifiers[0].values.iter().any(|v| v.key == "redux"));
        let p = Profile::build(1, merged, &[]);
        assert!(p.claimable("cut=redux|dr=sdr|res=1080p"));
    }
}
