//! Default release-name parser: raw name -> normalized evidence (the Python
//! core's `enc0re.matching.parser`).
//!
//! The parser only reports what the name says. It never guesses a value the
//! name doesn't contain. Missing facts are filled later from the variant
//! profile's attribute defaults, or the sighting goes to review.
//!
//! Every value of the variant profile is found by its label and aliases,
//! matched as whole words. Qualifiers use only those: they replace the built-in
//! patterns for their key. Attributes keep the built-in patterns for res, dr,
//! source and cut; the profile's spellings count when the built-in patterns
//! find no value the profile has.
//!
//! Adapter-supplied evidence wins over the parser, field by field (`merge`).
//! Bump PARSER_VERSION whenever the output for some name changes, here and in
//! the golden file and snapshots.
//!
//! The patterns use look-around, which the `regex` crate lacks, so they run on
//! `fancy-regex`. `core/tests/fixtures/parser_golden.json` started as the Python
//! parser's output for every name in its tests; the unit test below
//! checks each one.

use std::collections::{BTreeSet, HashSet};
use std::sync::LazyLock;

use fancy_regex::Regex;
use serde::ser::SerializeMap;
use serde::{Serialize, Serializer};
use serde_json::Value;
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::is_combining_mark;

use crate::variants::{AttributeDef, QualifierDef, ValueDef, alias_words};

pub const PARSER_VERSION: i64 = 4;

pub const RES: &str = "res";
pub const DR: &str = "dr";
pub const CUT: &str = "cut";
pub const EXTRA: &str = "extra";
pub const SOURCE: &str = "source";
/// Contract evidence field -> profile attribute key.
pub const NAMED_FIELDS: [(&str, &str); 4] =
    [("resolution", RES), ("dynamic_range", DR), ("cut", CUT), ("extra", EXTRA)];

/// Attribute key -> candidate values, in the order found. Several candidates
/// mean "one of these".
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Attributes(pub Vec<(String, Vec<String>)>);

impl Attributes {
    pub fn get(&self, key: &str) -> Option<&Vec<String>> {
        self.0.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }

    /// Set a key, keeping its place when it is already there (a Python dict).
    pub fn set(&mut self, key: &str, values: Vec<String>) {
        match self.0.iter_mut().find(|(k, _)| k == key) {
            Some(entry) => entry.1 = values,
            None => self.0.push((key.to_owned(), values)),
        }
    }

    pub fn remove(&mut self, key: &str) {
        self.0.retain(|(k, _)| k != key);
    }
}

impl Serialize for Attributes {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (k, v) in &self.0 {
            map.serialize_entry(k, v)?;
        }
        map.end()
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Evidence {
    pub group: Option<String>,
    /// movie | season | episode | multi_season | None (unknown).
    pub scope: Option<String>,
    pub season: Option<i64>,
    pub episode: Option<i64>,
    pub attributes: Attributes,
    pub parser_version: i64,
}

impl Evidence {
    pub fn to_json(&self) -> Value {
        serde_json::to_value(self).expect("evidence serializes")
    }
}

fn re(pattern: &str) -> Regex {
    Regex::new(pattern).expect("valid pattern")
}

/// Whole-token patterns: not touching a letter or digit on either side.
fn token(body: &str) -> Regex {
    re(&format!(r"(?i)(?<![a-z0-9])(?:{body})(?![a-z0-9])"))
}

static EXTENSION: LazyLock<Regex> = LazyLock::new(|| re(r"(?i)\.(mkv|mp4|avi|m2ts|ts|iso|nzb|torrent)$"));
/// Trailing site tags such as "[rartv]" or "(1)".
static TRAILING_TAG: LazyLock<Regex> = LazyLock::new(|| re(r"\s*[\[(][^\])]*[\])]\s*$"));
static SEPARATORS: LazyLock<Regex> = LazyLock::new(|| re(r"[\s._]+"));

/// Pixel heights name the encode. Loose markers (4K, 8K, UHD) count only when
/// no pixel height is given.
static RESOLUTION: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    ["4320p", "2160p", "1080p", "720p", "576p", "480p"].iter().map(|r| (token(r), *r)).collect()
});
static LOOSE_RESOLUTION: LazyLock<Vec<(Regex, &str)>> =
    LazyLock::new(|| vec![(token("8k"), "4320p"), (token("4k|uhd"), "2160p")]);
/// "4K Remastered", "4K Restoration", "8K Scan": how the film was mastered.
static MASTERING: LazyLock<Regex> =
    LazyLock::new(|| re(r"(?i)(?<![a-z0-9])[48]k\s+(remaster(ed)?|restor(ed|ation)|scan)(?![a-z0-9])"));
static DYNAMIC_RANGE: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    vec![
        (token(r"dv|dovi|dolby[ .]?vision"), "dv"),
        (token(r"hdr10(\+|plus|p)"), "hdr10plus"),
        (re(r"(?i)(?<![a-z0-9])hdr(10)?(?![a-z0-9+])"), "hdr"),
        (token("hlg"), "hlg"),
    ]
});
static CUTS: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    vec![
        (token("extended"), "extended"),
        (token(r"directors?'?s?[ .]?cut"), "directors"),
        (token("theatrical"), "theatrical"),
        (token("unrated"), "unrated"),
        (token("uncut"), "uncut"),
        (token("imax"), "imax"),
    ]
});
static SOURCES: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    vec![
        (token("remux"), "remux"),
        (token("blu-?ray|bdrip|brrip|bdremux"), "bluray"),
        (token("web-?rip"), "webrip"),
        (token("web-?dl|web"), "webdl"),
        (token("hdtv"), "hdtv"),
        (token("dvd(rip|5|9)?"), "dvd"),
    ]
});
static MULTI_SEASON: LazyLock<Regex> = LazyLock::new(|| {
    token(r"s\d{1,4}\s*-\s*s?\d{1,4}|s\d{1,4}s\d{1,4}|seasons?\s*\d{1,4}\s*-\s*\d{1,4}|complete\s+series")
});
static EPISODE: LazyLock<Regex> = LazyLock::new(|| re(r"(?i)(?<![a-z0-9])s(\d{1,4})\s*e(\d{1,4})"));
static CROSS_EPISODE: LazyLock<Regex> = LazyLock::new(|| re(r"(?i)(?<![a-z0-9x])(\d{1,2})x(\d{2,3})(?![a-z0-9])"));
/// "Season" followed by a year is a title ("Hunting Season 2025"), not a season.
static SEASON: LazyLock<Regex> = LazyLock::new(|| {
    re(r"(?i)(?<![a-z0-9])(?:s(\d{1,4})|season\s*(?!(?:19|20)\d{2}(?!\d))(\d{1,4}))(?![a-z0-9])")
});
/// Daily shows: a full date in the name marks one episode.
static DATE: LazyLock<Regex> =
    LazyLock::new(|| re(r"(?<![0-9])(19|20)\d{2}[ .-](0[1-9]|1[0-2])[ .-](0[1-9]|[12]\d|3[01])(?![0-9])"));

/// Words that rate a cut rather than name one. Next to another value of the
/// same qualifier they describe it; alone they are the value.
const RATING_WORDS: [&str; 3] = ["unrated", "uncut", "uncensored"];

/// Tokens that can sit before the group tag in the last dotted segment
/// ("WEB-DL-GRP", "x264-GRP").
const NOT_GROUP: [&str; 9] = ["dl", "web", "rip", "ray", "hd", "ma", "x", "es", "audio"];

fn is_match(pattern: &Regex, text: &str) -> bool {
    pattern.is_match(text).unwrap_or(false)
}

fn clean(raw: &str) -> String {
    let mut name = raw.trim().to_owned();
    // An extension can sit before a site tag ("Name-GRP.mkv [site]") or after it.
    while is_match(&EXTENSION, &name) || is_match(&TRAILING_TAG, &name) {
        name = EXTENSION.replace(&name, "").into_owned();
        name = TRAILING_TAG.replace(&name, "").into_owned();
    }
    name
}

/// Lower case without accents: "Café" and "Cafe" are one word.
fn fold(text: &str) -> String {
    text.to_lowercase().nfkd().filter(|c| !is_combining_mark(*c)).collect()
}

/// Spellings of one thing, replaced in this order. The text is lower case with
/// single spaces for separators ("h.264" is "h 264").
static SPELLINGS: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    [
        (r"web[ -]?dl", "webdl"),
        (r"web[ -]?rip", "webrip"),
        (r"blu[ -]?ray", "bluray"),
        (r"hdr10(?:plus|\+|p)", "hdrplus "),
        (r"hdr10", "hdr "),
        (r"dolby[ -]?vision|dovi", "dv"),
        (r"(?:ddp|dd\+)a", "ddp atmos "),
        (r"e-?ac-?3|ddp|dd\+", "ddp "),
        (r"ac-?3", "dd "),
        (r"hevc|h ?265", "h265"),
        (r"avc|h ?264", "h264"),
        (r"season 0*(\d+)", "s$1"),
        (r"s0*(\d+)", "s$1"),
    ]
    .into_iter()
    .map(|(body, with)| (re(&format!(r"(?<![a-z0-9])(?:{body})(?![a-z+])")), with))
    .collect()
});
static WORD: LazyLock<Regex> = LazyLock::new(|| re(r"\p{L}+|\p{N}+"));

/// The words of a release name in a fixed order, spelled one way. Two names of
/// the same title and season with the same words are the same release, whatever
/// their punctuation and word order.
pub fn name_words(raw_name: &str) -> Vec<String> {
    let plain = raw_name
        .replace("&amp;", "&")
        .replace("&#39;", "'")
        .replace("&#039;", "'")
        .replace("&apos;", "'")
        .replace("&quot;", "\"");
    let folded = fold(&clean(&plain)).replace('&', " and ").replace(['\'', '\u{2019}'], "");
    let mut text = SEPARATORS.replace_all(&folded, " ").into_owned();
    for (pattern, with) in SPELLINGS.iter() {
        text = pattern.replace_all(&text, *with).into_owned();
    }
    let mut words: Vec<String> = WORD.find_iter(&text).flatten().map(|m| m.as_str().to_owned()).collect();
    words.sort();
    words
}

/// Python's `re.split`: a separator at either end gives an empty piece.
fn split_separators(name: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut last = 0;
    for m in SEPARATORS.find_iter(name).flatten() {
        out.push(&name[last..m.start()]);
        last = m.end();
    }
    out.push(&name[last..]);
    out
}

fn group(name: &str) -> Option<String> {
    let pieces = split_separators(name);
    let last = pieces.last().copied().unwrap_or_default();
    let parts: Vec<&str> = last.split('-').collect();
    if parts.len() < 2 {
        return None;
    }
    let mut rest = &parts[1..];
    while let Some(first) = rest.first() {
        if NOT_GROUP.contains(&first.to_lowercase().as_str()) {
            rest = &rest[1..];
        } else {
            break;
        }
    }
    let group = rest.join("-");
    let group = group.trim();
    (!group.is_empty()).then(|| group.to_owned())
}

fn words(text: &str) -> Vec<String> {
    alias_words(&fold(text).replace('&', " and ")).split_whitespace().map(str::to_owned).collect()
}

/// The name without a leading title (the longest of `titles` it starts with).
/// The title is not read for tags: "South Park: Bigger, Longer & Uncut" names
/// no cut and "Hunting Season" no season.
fn after_title(text: &str, titles: &[String]) -> String {
    let tokens: Vec<&str> = text.split(' ').collect();
    let mut skip = 0;
    for title in titles {
        let want = words(title);
        let mut have: Vec<String> = Vec::new();
        let mut i = 0;
        while !want.is_empty() && i < tokens.len() && have.len() < want.len() {
            have.extend(words(tokens[i]));
            i += 1;
        }
        if !want.is_empty() && have == want && i < tokens.len() {
            skip = skip.max(i);
        }
    }
    tokens[skip..].join(" ")
}

fn all(patterns: &[(Regex, &str)], text: &str) -> Vec<String> {
    let mut found: Vec<String> = Vec::new();
    for (pattern, value) in patterns {
        if is_match(pattern, text) && !found.iter().any(|f| f == value) {
            found.push((*value).to_owned());
        }
    }
    found
}

fn resolutions(text: &str) -> Vec<String> {
    let found = all(&RESOLUTION, text);
    if !found.is_empty() {
        return found;
    }
    all(&LOOSE_RESOLUTION, &MASTERING.replace_all(text, " "))
}

/// Values in the order given, without rating words when another value is named.
fn drop_ratings(found: &[(String, BTreeSet<String>)]) -> Vec<String> {
    let named: Vec<String> = found
        .iter()
        .filter(|(_, spellings)| !spellings.iter().all(|s| RATING_WORDS.contains(&s.as_str())))
        .map(|(v, _)| v.clone())
        .collect();
    if !named.is_empty() && named.len() < found.len() {
        named
    } else {
        found.iter().map(|(v, _)| v.clone()).collect()
    }
}

fn number(m: Option<fancy_regex::Match<'_>>) -> Option<i64> {
    m.and_then(|m| m.as_str().parse().ok())
}

fn scope(text: &str) -> (Option<&'static str>, Option<i64>, Option<i64>) {
    if is_match(&MULTI_SEASON, text) {
        return (Some("multi_season"), None, None);
    }
    for pattern in [&*EPISODE, &*CROSS_EPISODE] {
        if let Ok(Some(c)) = pattern.captures(text) {
            return (Some("episode"), number(c.get(1)), number(c.get(2)));
        }
    }
    let mut seasons: HashSet<i64> = HashSet::new();
    for c in SEASON.captures_iter(text).flatten() {
        if let Some(n) = number(c.get(1).or(c.get(2))) {
            seasons.insert(n);
        }
    }
    if seasons.len() > 1 {
        return (Some("multi_season"), None, None);
    }
    if let Some(season) = seasons.into_iter().next() {
        return (Some("season"), Some(season), None);
    }
    if is_match(&DATE, text) {
        return (Some("episode"), None, None);
    }
    (None, None, None)
}

/// Values whose label or alias appears as whole words, longest spelling first;
/// a matched stretch can't also match a shorter spelling inside it. Rating
/// words give way to a named value.
fn spelled_values(values: &[ValueDef], words: &str) -> Vec<String> {
    let mut spellings: Vec<(String, &str)> = values
        .iter()
        .flat_map(|v| std::iter::once(&v.label).chain(&v.aliases).map(move |s| (alias_words(s), v.key.as_str())))
        .collect();
    // Stable, like Python's sorted().
    spellings.sort_by_key(|(s, _)| std::cmp::Reverse(s.chars().count()));
    let mut text = format!(" {words} ");
    let mut found: Vec<(String, BTreeSet<String>)> = Vec::new();
    for (spelling, value) in spellings {
        let needle = format!(" {spelling} ");
        if !spelling.is_empty() && text.contains(&needle) {
            text = text.replace(&needle, " | ");
            match found.iter_mut().find(|(v, _)| v == value) {
                Some(entry) => {
                    entry.1.insert(spelling);
                }
                None => found.push((value.to_owned(), BTreeSet::from([spelling]))),
            }
        }
    }
    // In the profile's order, like the built-in lists.
    let ordered: Vec<(String, BTreeSet<String>)> = values
        .iter()
        .filter_map(|v| found.iter().find(|(k, _)| *k == v.key).cloned())
        .collect();
    drop_ratings(&ordered)
}

/// Evidence from a release name; `qualifiers` and `attributes` from the current
/// profile, `titles` the catalog's names for the release's title, when known.
pub fn parse(raw_name: &str, qualifiers: &[QualifierDef], titles: &[String], attributes: &[AttributeDef]) -> Evidence {
    let name = clean(raw_name);
    // Matching runs on a space-separated copy; "HDR10+" keeps its plus.
    let text = after_title(&SEPARATORS.replace_all(&name, " "), titles);
    let (scope, season, episode) = scope(&text);
    let mut sources = all(&SOURCES, &text);
    if sources.iter().any(|s| s == "remux") {
        sources = vec!["remux".into()]; // "BluRay REMUX" is a remux
    }
    let cuts: Vec<(String, BTreeSet<String>)> =
        all(&CUTS, &text).into_iter().map(|v| (v.clone(), BTreeSet::from([v]))).collect();
    let mut found = Attributes(vec![
        (RES.into(), resolutions(&text)),
        (DR.into(), all(&DYNAMIC_RANGE, &text)),
        (CUT.into(), drop_ratings(&cuts)),
        (SOURCE.into(), sources),
    ]);
    for q in qualifiers {
        found.remove(&q.key);
    }
    found.0.retain(|(_, v)| !v.is_empty());
    let words = alias_words(&text);
    for attr in attributes {
        let known = found.get(&attr.key).is_some_and(|vals| vals.iter().any(|v| attr.values.iter().any(|x| x.key == *v)));
        if known {
            continue;
        }
        let values = spelled_values(&attr.values, &words);
        if !values.is_empty() {
            found.set(&attr.key, values);
        }
    }
    for q in qualifiers {
        let values = spelled_values(&q.values, &words);
        if !values.is_empty() {
            found.set(&q.key, values);
        }
    }
    Evidence {
        group: group(&name),
        scope: scope.map(str::to_owned),
        season,
        episode,
        attributes: found,
        parser_version: PARSER_VERSION,
    }
}

fn as_list(value: &Value) -> Vec<String> {
    let text = |v: &Value| match v {
        Value::String(s) => s.clone(),
        other => other.to_string(),
    };
    match value {
        Value::Array(items) => items.iter().map(text).collect(),
        other => vec![text(other)],
    }
}

/// Apply adapter evidence (contract shape) over the parser's, field by field.
pub fn merge(parsed: Evidence, adapter: Option<&Value>) -> Evidence {
    let Some(adapter) = adapter.and_then(Value::as_object).filter(|a| !a.is_empty()) else {
        return parsed;
    };
    let mut out = parsed;
    let present = |name: &str| adapter.get(name).filter(|v| !v.is_null());
    if let Some(v) = present("group") {
        out.group = v.as_str().map(str::to_owned);
    }
    if let Some(v) = present("scope") {
        out.scope = v.as_str().map(str::to_owned);
    }
    if let Some(v) = present("season") {
        out.season = v.as_i64();
    }
    if let Some(v) = present("episode") {
        out.episode = v.as_i64();
    }
    let scope = adapter.get("scope").and_then(Value::as_str);
    if adapter.contains_key("scope") && matches!(scope, Some("movie" | "multi_season")) {
        // An explicit scope overrides season/episode numbers the parser found.
        if !adapter.contains_key("season") {
            out.season = None;
        }
        if !adapter.contains_key("episode") {
            out.episode = None;
        }
    } else if scope == Some("season") && !adapter.contains_key("episode") {
        out.episode = None;
    }
    for (name, key) in NAMED_FIELDS {
        if let Some(v) = present(name) {
            out.attributes.set(key, as_list(v));
        }
    }
    if let Some(attrs) = adapter.get("attributes").and_then(Value::as_object) {
        for (key, value) in attrs {
            out.attributes.set(key, as_list(value));
        }
    }
    out
}

pub fn evidence_for(
    raw_name: &str,
    adapter: Option<&Value>,
    qualifiers: &[QualifierDef],
    titles: &[String],
    attributes: &[AttributeDef],
) -> Evidence {
    merge(parse(raw_name, qualifiers, titles, attributes), adapter)
}

// ---------------------------------------------------------------- display details

/// What a release name says about the file, worded for people. Display only:
/// matching and claims never read it. None: the name doesn't say.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Details {
    pub dynamic_range: Option<String>,
    pub source: Option<String>,
    /// The name's own word: "x265" is an encode, "HEVC" an untouched stream.
    pub video: Option<String>,
    pub audio: Option<String>,
    /// REPACK, PROPER, REPACK2...
    pub version: Option<String>,
}

static VIDEO: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    vec![
        (token("x265"), "x265"),
        (token("x264"), "x264"),
        (token("h ?265"), "H.265"),
        (token("h ?264"), "H.264"),
        (token("hevc"), "HEVC"),
        (token("avc"), "AVC"),
        (token("av1"), "AV1"),
        (token("vc-?1"), "VC-1"),
        (token("mpeg-?2"), "MPEG-2"),
        (token("xvid"), "XviD"),
    ]
});
/// Codec, then its channels ("DDP5.1" is "DDP5 1" here). The first that matches wins.
static AUDIO: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    [
        (r"true-?hd", "TrueHD"),
        (r"dts[- ]?hd[- ]?ma", "DTS-HD MA"),
        // Not "DTS x264".
        (r"dts[-: ]?x(?!\d)", "DTS:X"),
        (r"dts[- ]?hd(?:[- ]?hra?)?", "DTS-HD HRA"),
        (r"dts", "DTS"),
        (r"(?:ddp|dd\+)a", "DDPA"),
        (r"e-?ac-?3|ddp|dd\+", "DDP"),
        (r"ac-?3|dd", "DD"),
        (r"flac", "FLAC"),
        (r"l?pcm", "LPCM"),
        (r"aac", "AAC"),
        (r"opus", "Opus"),
    ]
    .into_iter()
    .map(|(codec, label)| {
        (re(&format!(r"(?i)(?<![a-z0-9])(?:{codec})(?![a-z+])(?: ?atmos)? ?(?:([1-9]) ([0-2])(?![a-z0-9]))?")), label)
    })
    .collect()
});
static ATMOS: LazyLock<Regex> = LazyLock::new(|| token("atmos"));
static UHD: LazyLock<Regex> = LazyLock::new(|| token("uhd"));
static BLURAY_RIP: LazyLock<Regex> = LazyLock::new(|| token("blu-?ray-?rip"));
static VERSION: LazyLock<Regex> = LazyLock::new(|| token(r"((?:repack|proper|rerip)\d?)"));

/// `titles`: the catalog's names for the title, so "Charlotte's Web" isn't a source.
pub fn details(raw_name: &str, titles: &[String]) -> Details {
    let text = after_title(&SEPARATORS.replace_all(&clean(raw_name), " "), titles);
    let first = |patterns: &[(Regex, &str)]| patterns.iter().find(|(p, _)| is_match(p, &text)).map(|(_, l)| (*l).to_owned());

    let ranges = all(&DYNAMIC_RANGE, &text);
    let has = |value: &str| ranges.iter().any(|r| r == value);
    let mut range: Vec<&str> = Vec::new();
    if has("dv") {
        range.push("DV");
    }
    if has("hdr10plus") {
        range.push("HDR10+");
    } else if has("hdr") {
        range.push("HDR10");
    }
    if has("hlg") {
        range.push("HLG");
    }

    let sources = all(&SOURCES, &text);
    let from = |value: &str| {
        sources.iter().any(|s| s == value) || (value == "bluray" && is_match(&BLURAY_RIP, &text))
    };
    let mut source = Vec::new();
    if from("bluray") || from("remux") {
        if is_match(&UHD, &text) {
            source.push("UHD");
        }
        if from("bluray") {
            source.push("BluRay");
        }
        if from("remux") {
            source.push("REMUX");
        }
    } else if from("webrip") {
        source.push("WEBRip");
    } else if from("webdl") {
        source.push("WEB-DL");
    } else if from("hdtv") {
        source.push("HDTV");
    } else if from("dvd") {
        source.push("DVD");
    }

    let audio = AUDIO.iter().find_map(|(pattern, label)| {
        let found = pattern.captures(&text).ok().flatten()?;
        let mut out = match (*label, is_match(&ATMOS, &text)) {
            ("DDP", true) => "DDPA".to_owned(),
            ("TrueHD", true) => "TrueHD Atmos".to_owned(),
            _ => (*label).to_owned(),
        };
        if let (Some(a), Some(b)) = (found.get(1), found.get(2)) {
            out.push_str(&format!(" {}.{}", a.as_str(), b.as_str()));
        }
        Some(out)
    });
    let join = |parts: Vec<&str>| (!parts.is_empty()).then(|| parts.join(" "));
    Details {
        dynamic_range: join(range),
        source: join(source),
        video: first(&VIDEO),
        audio,
        version: VERSION.captures(&text).ok().flatten().and_then(|c| c.get(1)).map(|m| m.as_str().to_uppercase()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn matches_the_python_parser() {
        let golden: Value = serde_json::from_str(include_str!("../../tests/fixtures/parser_golden.json")).unwrap();
        assert_eq!(golden["parser_version"], json!(PARSER_VERSION));
        let configs = golden["configs"].as_object().unwrap();
        let mut failures = Vec::new();
        let cases = golden["cases"].as_array().unwrap();
        for case in cases {
            let config = &configs[case["config"].as_str().unwrap()];
            let qualifiers: Vec<QualifierDef> = serde_json::from_value(config["qualifiers"].clone()).unwrap();
            let attributes: Vec<AttributeDef> = serde_json::from_value(config["attributes"].clone()).unwrap();
            let titles: Vec<String> = serde_json::from_value(config["titles"].clone()).unwrap();
            let name = case["name"].as_str().unwrap();
            let adapter = Some(&case["adapter"]).filter(|a| !a.is_null());
            let got = evidence_for(name, adapter, &qualifiers, &titles, &attributes).to_json();
            if got != case["evidence"] {
                failures.push(format!("{name:?} [{}] {:?}\n  want {}\n  got  {got}", case["config"], case["adapter"], case["evidence"]));
            }
        }
        assert!(failures.is_empty(), "{} of {} cases differ:\n{}", failures.len(), cases.len(), failures.join("\n"));
    }
}

#[cfg(test)]
mod details_tests {
    use super::*;

    #[test]
    fn details_of_names() {
        let titles = ["Movie: Part".to_owned(), "Charlotte's Web".to_owned()];
        for (name, want) in [
            ("Movie: Part 1986 REPACK 2160p UHD BluRay DD+ 7.1 DV HDR x265-GRP", ["DV HDR10", "UHD BluRay", "x265", "DDP 7.1", "REPACK"]),
            ("Movie Part 1986 REPACK UHD BluRay 2160p DDP 7 1 DV HDR x265-GRP", ["DV HDR10", "UHD BluRay", "x265", "DDP 7.1", "REPACK"]),
            ("Movie Part 1986 BluRay 1080p DDP 5 1 x264-GRP", ["", "BluRay", "x264", "DDP 5.1", ""]),
            ("Movie.Part.1986.2160p.WEB-DL.DDPA5.1.DV.H.265-GRP", ["DV", "WEB-DL", "H.265", "DDPA 5.1", ""]),
            ("Movie.Part.1986.2160p.WEB-DL.DDP5.1.Atmos.HDR10+.H.265-GRP", ["HDR10+", "WEB-DL", "H.265", "DDPA 5.1", ""]),
            ("Movie.Part.1986.2160p.WEB-DL.DDP.Atmos.5.1.HEVC-GRP", ["", "WEB-DL", "HEVC", "DDPA 5.1", ""]),
            ("Movie.Part.1986.PROPER.UHD.BluRay.2160p.TrueHD.Atmos.7.1.DV.HDR10+.HEVC.REMUX-GRP", ["DV HDR10+", "UHD BluRay REMUX", "HEVC", "TrueHD Atmos 7.1", "PROPER"]),
            ("Movie.Part.1986.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-GRP", ["", "BluRay REMUX", "AVC", "DTS-HD MA 5.1", ""]),
            ("Movie.Part.1986.REPACK2.1080p.WEBRip.AAC2.0.x264-GRP", ["", "WEBRip", "x264", "AAC 2.0", "REPACK2"]),
            ("Charlottes Web 2006 1080p BluRay FLAC 2.0 x264-GRP", ["", "BluRay", "x264", "FLAC 2.0", ""]),
            ("Movie Part 1986 UHD BlurayRip 2160p DDP 5 1 HDR10Plus x265-GRP", ["HDR10+", "UHD BluRay", "x265", "DDP 5.1", ""]),
            ("Movie Part 1986 1080p BluRay DTS x264-GRP", ["", "BluRay", "x264", "DTS", ""]),
            ("Movie Part 1986 2160p BluRay DTS-X 7.1 x265-GRP", ["", "BluRay", "x265", "DTS:X 7.1", ""]),
            ("Movie Part 1986-GRP", ["", "", "", "", ""]),
        ] {
            let d = details(name, &titles);
            let got = [d.dynamic_range, d.source, d.video, d.audio, d.version].map(Option::unwrap_or_default);
            assert_eq!(got, want.map(str::to_owned), "{name}");
        }
    }
}
