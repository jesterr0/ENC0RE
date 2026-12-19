//! Checklist permissions and Markdown task list import and export (the
//! Python core's `enc0re.checklists`).

use std::sync::LazyLock;

use fancy_regex::{Captures, Regex as FancyRegex};
use regex::Regex;

use crate::web::pyval::py_strip;

pub const MAX_ITEMS: i64 = 10_000;
pub const MAX_DESCRIPTION: usize = 2000;
pub const MAX_TITLE: usize = 300;
pub const MAX_NOTE: usize = 1000;

// Python's `\s` (str patterns) also matches \x1c-\x1f; Rust's doesn't.
static TASK_PREFIX: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:[-*+][\s\x1c-\x1f]+)?\[([ xX]?)\][\s\x1c-\x1f]*").expect("task prefix"));
static BULLET_PREFIX: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[-*+][\s\x1c-\x1f]+").expect("bullet"));
static SKIPPED_LINE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^(?:#|>|-{3,}$|\*{3,}$|_{3,}$)").expect("skipped"));
static ESCAPED_DASH: LazyLock<FancyRegex> = LazyLock::new(|| FancyRegex::new(r" (\\+)-(?= )").expect("escaped dash"));
static DASH: LazyLock<FancyRegex> = LazyLock::new(|| FancyRegex::new(r" (\\*)-(?= )").expect("dash"));

/// Python's `str.splitlines()`: every line boundary it knows, no trailing
/// empty line.
pub fn splitlines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut chars = text.char_indices().peekable();
    while let Some((i, c)) = chars.next() {
        if matches!(c, '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}') {
            out.push(&text[start..i]);
            let mut end = i + c.len_utf8();
            if c == '\r' && chars.peek().is_some_and(|(_, n)| *n == '\n') {
                chars.next();
                end += 1;
            }
            start = end;
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

/// `" ".join(text.splitlines())`: one line.
pub fn one_line(text: &str) -> String {
    splitlines(text).join(" ")
}

pub struct NewItem {
    pub title: String,
    pub note: String,
    pub done: bool,
}

/// Items from pasted text: Markdown tasks, bullets or plain lines; `title - note`.
pub fn parse_items(text: &str) -> Vec<NewItem> {
    let mut items = Vec::new();
    for line in splitlines(text) {
        let line = py_strip(line);
        if line.is_empty() || SKIPPED_LINE.is_match(line) {
            continue;
        }
        let task = TASK_PREFIX.captures(line);
        let content = match &task {
            Some(t) => line[t.get(0).map_or(0, |m| m.end())..].to_owned(),
            None => BULLET_PREFIX.replace(line, "").into_owned(),
        };
        let spaced = format!(" {content}");
        let (title, note) = spaced.split_once(" - ").unwrap_or((&spaced, ""));
        let (title, note) = (py_strip(title), py_strip(note));
        let title = ESCAPED_DASH
            .replace_all(title, |c: &Captures| format!(" {}-", &c[1][1..]))
            .into_owned();
        let (title, note) = if title.is_empty() { (note.to_owned(), String::new()) } else { (title, note.to_owned()) };
        if !title.is_empty() {
            let done = task.as_ref().and_then(|t| t.get(1)).is_some_and(|m| m.as_str().eq_ignore_ascii_case("x"));
            items.push(NewItem { title, note, done });
        }
    }
    items
}

/// The list as a Markdown task list, the format `parse_items` reads back.
pub fn export_tasks(name: &str, description: &str, items: &[(String, String, bool)]) -> String {
    let mut lines = vec![format!("# {name}"), String::new()];
    if !description.is_empty() {
        lines.extend(splitlines(description).into_iter().map(|line| format!("> {line}")));
        lines.push(String::new());
    }
    for (title, note, done) in items {
        let title = DASH.replace_all(title, |c: &Captures| format!(" \\{}-", &c[1])).into_owned();
        let task = format!("- [{}] {title}", if *done { 'x' } else { ' ' });
        lines.push(if note.is_empty() { task } else { format!("{task} - {note}") });
    }
    lines.join("\n") + "\n"
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_lines_like_python() {
        assert_eq!(splitlines("a\r\nb\rc\nd\x1ce\u{2028}f\n"), vec!["a", "b", "c", "d", "e", "f"]);
        assert_eq!(splitlines("a\n\nb"), vec!["a", "", "b"]);
        assert!(splitlines("").is_empty());
        assert_eq!(splitlines("\n"), vec![""]);
    }

    #[test]
    fn parses_and_exports_tasks() {
        let items = parse_items("# Heading\n- [x] Done - with note\n* plain bullet\n[ ] bare task\n---\n> quote\n - - only note\nword \\- dash - n");
        let got: Vec<(String, String, bool)> = items.into_iter().map(|i| (i.title, i.note, i.done)).collect();
        assert_eq!(
            got,
            vec![
                ("Done".into(), "with note".into(), true),
                ("plain bullet".into(), String::new(), false),
                ("bare task".into(), String::new(), false),
                ("only note".into(), String::new(), false),
                ("word - dash".into(), "n".into(), false),
            ]
        );
        let text = export_tasks("L", "d1\nd2", &[("a - b".into(), "n".into(), true), ("c".into(), String::new(), false)]);
        assert_eq!(text, "# L\n\n> d1\n> d2\n\n- [x] a \\- b - n\n- [ ] c\n");
    }
}
