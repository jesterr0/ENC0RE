//! Custom CSS (the Python core's `enc0re.css`): the checks every stored
//! stylesheet passes, and palette stylesheets.
//!
//! Managers write site and theme CSS; members may write personal CSS. Each is
//! served as its own stylesheet, so the risk left is loading other resources
//! and leaking page contents through them. Nothing may load from outside this
//! site: no `@import`, and `url()`, `src()` and the string arguments of
//! `image-set()` must point at an uploaded file under `/media/`, at `data:`, or
//! at a fragment.
//!
//! The text is tokenized the way tinycss2 (the Python core's parser) does it,
//! undoing CSS escapes, so the same text is refused with the same message at
//! the same line and column.

use serde_json::Value;

pub const MAX_CSS_BYTES: usize = 100 * 1024;
const BLOCKED_AT_RULES: &[&str] = &["import", "namespace"];
const URL_FUNCTIONS: &[&str] = &["url", "src"];
/// Functions whose string arguments are URLs.
const IMAGE_FUNCTIONS: &[&str] = &["image-set", "-webkit-image-set", "image", "cross-fade"];

#[derive(Debug, PartialEq)]
pub struct CssRejected(pub String);

// ---------------------------------------------------------------- tokens

#[derive(Debug, Clone, PartialEq)]
enum Kind {
    Whitespace,
    Literal(String),
    Ident,
    AtKeyword(String),
    Hash,
    Str(String),
    Url(String),
    Number,
    UnicodeRange,
    Error(String),
    Function(String, Vec<Node>),
    /// `{`, `[` or `(` and its content.
    Block(char, Vec<Node>),
}

#[derive(Debug, Clone, PartialEq)]
struct Node {
    line: usize,
    column: usize,
    kind: Kind,
}

impl Node {
    fn where_(&self) -> String {
        format!("line {}, column {}", self.line, self.column)
    }
}

/// webencodings' `ascii_lower`: only A-Z change.
fn ascii_lower(s: &str) -> String {
    s.chars().map(|c| c.to_ascii_lowercase()).collect()
}

struct Tokenizer {
    css: Vec<char>,
}

fn is_hex(c: char) -> bool {
    c.is_ascii_hexdigit()
}

impl Tokenizer {
    fn at(&self, pos: usize) -> Option<char> {
        self.css.get(pos).copied()
    }

    fn starts_with(&self, pos: usize, s: &str) -> bool {
        s.chars().enumerate().all(|(k, c)| self.at(pos + k) == Some(c))
    }

    fn is_ws(&self, pos: usize) -> bool {
        matches!(self.at(pos), Some(' ' | '\n' | '\t'))
    }

    fn is_name_start(&self, pos: usize) -> bool {
        matches!(self.at(pos), Some(c) if c.is_ascii_alphabetic() || c == '_' || (c as u32) > 0x7F)
    }

    fn is_ident_start(&self, pos: usize) -> bool {
        if self.is_name_start(pos) {
            return true;
        }
        match self.at(pos) {
            Some('-') => {
                let next = pos + 1;
                (next < self.css.len() && (self.is_name_start(next) || self.at(next) == Some('-')))
                    || (self.starts_with(next, "\\") && !self.starts_with(next, "\\\n"))
            }
            Some('\\') => !self.starts_with(pos, "\\\n"),
            _ => false,
        }
    }

    fn consume_ident(&self, mut pos: usize) -> (String, usize) {
        let mut out = String::new();
        while let Some(c) = self.at(pos) {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' || (c as u32) > 0x7F {
                out.push(c);
                pos += 1;
            } else if c == '\\' && !self.starts_with(pos, "\\\n") {
                let (escaped, next) = self.consume_escape(pos + 1);
                out.push(escaped);
                pos = next;
            } else {
                break;
            }
        }
        (out, pos)
    }

    /// After a `\` that is a valid escape.
    fn consume_escape(&self, pos: usize) -> (char, usize) {
        let mut end = pos;
        while end < self.css.len() && end - pos < 6 && is_hex(self.css[end]) {
            end += 1;
        }
        if end > pos {
            let hex: String = self.css[pos..end].iter().collect();
            let code = u32::from_str_radix(&hex, 16).unwrap_or(0);
            if self.is_ws(end) {
                end += 1;
            }
            let c = if code == 0 { None } else { char::from_u32(code) };
            return (c.unwrap_or('\u{FFFD}'), end);
        }
        match self.at(pos) {
            Some(c) => (c, pos + 1),
            None => ('\u{FFFD}', pos),
        }
    }

    /// (value, new position, error message). `value` is None for a bad string.
    fn consume_quoted_string(&self, mut pos: usize) -> (Option<String>, usize, Option<&'static str>) {
        let quote = self.css[pos];
        pos += 1;
        let mut out = String::new();
        while let Some(c) = self.at(pos) {
            if c == quote {
                return (Some(out), pos + 1, None);
            } else if c == '\\' {
                pos += 1;
                if let Some(next) = self.at(pos) {
                    if next == '\n' {
                        pos += 1;
                    } else {
                        let (escaped, after) = self.consume_escape(pos);
                        out.push(escaped);
                        pos = after;
                    }
                }
            } else if c == '\n' {
                return (None, pos, Some("Bad string token"));
            } else {
                out.push(c);
                pos += 1;
            }
        }
        (Some(out), pos, Some("EOF in string"))
    }

    /// After the `(` of `url(`. (value, new position, error message).
    fn consume_url(&self, mut pos: usize) -> (Option<String>, usize, Option<&'static str>) {
        let length = self.css.len();
        while self.is_ws(pos) {
            pos += 1;
        }
        if pos >= length {
            return (Some(String::new()), pos, Some("EOF in URL"));
        }
        let mut error = None;
        let value: Option<String>;
        let c = self.css[pos];
        if c == '"' || c == '\'' {
            let (v, p, e) = self.consume_quoted_string(pos);
            value = v;
            pos = p;
            error = e;
        } else if c == ')' {
            return (Some(String::new()), pos + 1, None);
        } else {
            let mut out = String::new();
            loop {
                let Some(c) = self.at(pos) else {
                    return (Some(out), pos, Some("EOF in URL"));
                };
                if c == ')' {
                    return (Some(out), pos + 1, error);
                } else if matches!(c, ' ' | '\n' | '\t') {
                    value = Some(out);
                    pos += 1;
                    break;
                } else if c == '\\' && !self.starts_with(pos, "\\\n") {
                    let (escaped, after) = self.consume_escape(pos + 1);
                    out.push(escaped);
                    pos = after;
                } else if matches!(c, '"' | '\'' | '(') || is_non_printable(c) {
                    value = None;
                    pos += 1;
                    break;
                } else {
                    out.push(c);
                    pos += 1;
                }
            }
        }
        if let Some(v) = &value {
            while self.is_ws(pos) {
                pos += 1;
            }
            if pos < length {
                if self.css[pos] == ')' {
                    return (Some(v.clone()), pos + 1, error);
                }
            } else {
                return (Some(v.clone()), pos, error.or(Some("EOF in URL")));
            }
        }
        // The remnants of a bad URL.
        while pos < length {
            if self.starts_with(pos, "\\)") {
                pos += 2;
            } else if self.css[pos] == ')' {
                pos += 1;
                break;
            } else {
                pos += 1;
            }
        }
        (None, pos, Some("bad URL token"))
    }

    /// After the `+` of `U+`.
    fn consume_unicode_range(&self, mut pos: usize) -> usize {
        let length = self.css.len();
        let max_pos = (pos + 6).min(length);
        let start_pos = pos;
        while pos < max_pos && is_hex(self.css[pos]) {
            pos += 1;
        }
        let digits = pos - start_pos;
        let q_start = pos;
        while pos < max_pos && self.css[pos] == '?' {
            pos += 1;
        }
        let _ = digits;
        if pos == q_start && pos + 1 < length && self.css[pos] == '-' && is_hex(self.css[pos + 1]) {
            pos += 1;
            let max_pos = (pos + 6).min(length);
            while pos < max_pos && is_hex(self.css[pos]) {
                pos += 1;
            }
        }
        pos
    }

    /// `[-+]?([0-9]*\.)?[0-9]+([eE][+-]?[0-9]+)?` at `pos`: its end.
    fn match_number(&self, pos: usize) -> Option<usize> {
        let digits = |mut p: usize| {
            let start = p;
            while matches!(self.at(p), Some('0'..='9')) {
                p += 1;
            }
            (p, p - start)
        };
        let mut p = pos;
        if matches!(self.at(p), Some('+' | '-')) {
            p += 1;
        }
        // ([0-9]*\.)? then [0-9]+, backtracking as a regex would.
        let (after_int, n_int) = digits(p);
        let mut end = None;
        if self.at(after_int) == Some('.') {
            let (after_frac, n_frac) = digits(after_int + 1);
            if n_frac > 0 {
                end = Some(after_frac);
            }
        }
        let mut end = match end {
            Some(e) => e,
            None if n_int > 0 => after_int,
            None => return None,
        };
        if matches!(self.at(end), Some('e' | 'E')) {
            let mut q = end + 1;
            if matches!(self.at(q), Some('+' | '-')) {
                q += 1;
            }
            let (after_exp, n_exp) = digits(q);
            if n_exp > 0 {
                end = after_exp;
            }
        }
        Some(end)
    }

    fn tokenize(&self) -> Vec<Node> {
        let css = &self.css;
        let length = css.len();
        let mut pos = 0;
        let mut line = 1;
        let mut last_newline: isize = -1;
        let mut counted = 0; // newlines before `counted` are in `line`
        // Stack of (tokens so far, end char) for open blocks.
        let mut stack: Vec<(Vec<Node>, Option<char>)> = Vec::new();
        let mut tokens: Vec<Node> = Vec::new();
        let mut end_char: Option<char> = None;

        while pos < length {
            for (i, c) in css.iter().enumerate().take(pos).skip(counted) {
                if *c == '\n' {
                    line += 1;
                    last_newline = i as isize;
                }
            }
            counted = pos;
            let column = (pos as isize - last_newline) as usize;
            let start = pos;
            let c = css[pos];
            let node = |kind: Kind| Node { line, column, kind };

            if matches!(c, ' ' | '\n' | '\t') {
                pos += 1;
                while self.is_ws(pos) {
                    pos += 1;
                }
                tokens.push(node(Kind::Whitespace));
                continue;
            } else if matches!(c, 'U' | 'u')
                && pos + 2 < length
                && css[pos + 1] == '+'
                && (is_hex(css[pos + 2]) || css[pos + 2] == '?')
            {
                pos = self.consume_unicode_range(pos + 2);
                tokens.push(node(Kind::UnicodeRange));
                continue;
            } else if self.starts_with(pos, "-->") {
                tokens.push(node(Kind::Literal("-->".into())));
                pos += 3;
                continue;
            } else if self.is_ident_start(pos) {
                let (value, after) = self.consume_ident(pos);
                pos = after;
                if self.at(pos) != Some('(') {
                    tokens.push(node(Kind::Ident));
                    continue;
                }
                pos += 1;
                if ascii_lower(&value) == "url" {
                    let mut url_pos = pos;
                    while self.is_ws(url_pos) {
                        url_pos += 1;
                    }
                    if url_pos >= length || !matches!(css[url_pos], '"' | '\'') {
                        let (value, after, error) = self.consume_url(pos);
                        pos = after;
                        if let Some(v) = value {
                            tokens.push(node(Kind::Url(v)));
                        }
                        if let Some(e) = error {
                            tokens.push(node(Kind::Error(e.into())));
                        }
                        continue;
                    }
                }
                stack.push((std::mem::take(&mut tokens), end_char));
                tokens.push(node(Kind::Function(value, Vec::new())));
                // The function's arguments are collected in a fresh list.
                let function = tokens.pop().expect("just pushed");
                stack.push((vec![function], Some('\u{0}')));
                end_char = Some(')');
                continue;
            }

            if let Some(end) = self.match_number(pos) {
                pos = end;
                if pos < length && self.is_ident_start(pos) {
                    let (_, after) = self.consume_ident(pos);
                    pos = after;
                } else if self.at(pos) == Some('%') {
                    pos += 1;
                }
                tokens.push(node(Kind::Number));
            } else if c == '@' {
                pos += 1;
                if pos < length && self.is_ident_start(pos) {
                    let (value, after) = self.consume_ident(pos);
                    pos = after;
                    tokens.push(node(Kind::AtKeyword(value)));
                } else {
                    tokens.push(node(Kind::Literal("@".into())));
                }
            } else if c == '#' {
                pos += 1;
                let next = self.at(pos);
                let hash_char = matches!(next, Some(n) if n.is_ascii_alphanumeric() || n == '-' || n == '_' || (n as u32) > 0x7F)
                    || (next == Some('\\') && !self.starts_with(pos, "\\\n"));
                if pos < length && hash_char {
                    let (_, after) = self.consume_ident(pos);
                    pos = after;
                    tokens.push(node(Kind::Hash));
                } else {
                    tokens.push(node(Kind::Literal("#".into())));
                }
            } else if matches!(c, '{' | '[' | '(') {
                let close = match c {
                    '{' => '}',
                    '[' => ']',
                    _ => ')',
                };
                stack.push((std::mem::take(&mut tokens), end_char));
                stack.push((vec![node(Kind::Block(c, Vec::new()))], Some('\u{0}')));
                end_char = Some(close);
                pos += 1;
            } else if Some(c) == end_char {
                close_block(&mut stack, &mut tokens, &mut end_char);
                pos += 1;
            } else if matches!(c, '}' | ']' | ')') {
                tokens.push(node(Kind::Error(format!("Unmatched {c}"))));
                pos += 1;
            } else if c == '"' || c == '\'' {
                let (value, after, error) = self.consume_quoted_string(pos);
                pos = after;
                if let Some(v) = value {
                    tokens.push(node(Kind::Str(v)));
                }
                if let Some(e) = error {
                    tokens.push(node(Kind::Error(e.into())));
                }
            } else if self.starts_with(pos, "/*") {
                // Comments are skipped (`skip_comments=True`).
                match find(css, pos + 2, "*/") {
                    Some(end) => pos = end + 2,
                    None => break,
                }
            } else if self.starts_with(pos, "<!--") {
                tokens.push(node(Kind::Literal("<!--".into())));
                pos += 4;
            } else if self.starts_with(pos, "||") {
                tokens.push(node(Kind::Literal("||".into())));
                pos += 2;
            } else if matches!(c, '~' | '|' | '^' | '$' | '*') {
                pos += 1;
                if self.at(pos) == Some('=') {
                    pos += 1;
                    tokens.push(node(Kind::Literal(format!("{c}="))));
                } else {
                    tokens.push(node(Kind::Literal(c.to_string())));
                }
            } else {
                tokens.push(node(Kind::Literal(c.to_string())));
                pos += 1;
            }
            let _ = start;
        }
        // Blocks still open at the end are closed as they are.
        while !stack.is_empty() {
            close_block(&mut stack, &mut tokens, &mut end_char);
        }
        tokens
    }
}

/// Pop an open block: its collected tokens become its content.
fn close_block(stack: &mut Vec<(Vec<Node>, Option<char>)>, tokens: &mut Vec<Node>, end_char: &mut Option<char>) {
    let (mut holder, _) = stack.pop().expect("an open block");
    let mut block = holder.pop().expect("the block node");
    let content = std::mem::take(tokens);
    match &mut block.kind {
        Kind::Function(_, args) => *args = content,
        Kind::Block(_, inner) => *inner = content,
        _ => unreachable!("only functions and blocks are opened"),
    }
    let (outer, outer_end) = stack.pop().expect("the enclosing list");
    *tokens = outer;
    tokens.push(block);
    *end_char = outer_end;
}

fn find(css: &[char], from: usize, needle: &str) -> Option<usize> {
    let needle: Vec<char> = needle.chars().collect();
    (from..css.len().saturating_sub(needle.len() - 1)).find(|&i| css[i..].starts_with(&needle))
}

fn is_non_printable(c: char) -> bool {
    matches!(c as u32, 0x00..=0x08 | 0x0B | 0x0E..=0x1F | 0x7F)
}

// ---------------------------------------------------------------- rules

enum Rule {
    Qualified { prelude: Vec<Node>, content: Vec<Node> },
    At { lower: String, line: usize, column: usize, prelude: Vec<Node>, content: Option<Vec<Node>> },
    Error(Node),
}

/// tinycss2's `parse_stylesheet(skip_comments=True, skip_whitespace=True)`.
fn parse_stylesheet(tokens: Vec<Node>) -> Vec<Rule> {
    let mut rules = Vec::new();
    let mut iter = tokens.into_iter();
    while let Some(token) = iter.next() {
        match &token.kind {
            Kind::Whitespace => {}
            Kind::Literal(l) if l == "<!--" || l == "-->" => {}
            Kind::AtKeyword(name) => {
                let (lower, line, column) = (ascii_lower(name), token.line, token.column);
                let mut prelude = Vec::new();
                let mut content = None;
                for t in iter.by_ref() {
                    match t.kind {
                        Kind::Block('{', inner) => {
                            content = Some(inner);
                            break;
                        }
                        Kind::Literal(ref l) if l == ";" => break,
                        _ => prelude.push(t),
                    }
                }
                rules.push(Rule::At { lower, line, column, prelude, content });
            }
            Kind::Block('{', _) => {
                let Kind::Block(_, content) = token.kind else { unreachable!() };
                rules.push(Rule::Qualified { prelude: Vec::new(), content });
            }
            _ => {
                let mut prelude = vec![token];
                let mut content = None;
                for t in iter.by_ref() {
                    if let Kind::Block('{', inner) = t.kind {
                        content = Some(inner);
                        break;
                    }
                    prelude.push(t);
                }
                match content {
                    Some(content) => rules.push(Rule::Qualified { prelude, content }),
                    None => {
                        let last = prelude.last().expect("the first token");
                        rules.push(Rule::Error(Node {
                            line: last.line,
                            column: last.column,
                            kind: Kind::Error("EOF reached before {} block for a qualified rule.".into()),
                        }));
                    }
                }
            }
        }
    }
    rules
}

// ---------------------------------------------------------------- checks

/// `^/media/(?:asset|logo|favicon|background)-[0-9a-f]{16}\.[a-z0-9]{2,5}$`
fn local_url(value: &str) -> bool {
    let Some(rest) = value.strip_prefix("/media/") else { return false };
    let Some((kind, rest)) = rest.split_once('-') else { return false };
    let Some((hash, ext)) = rest.split_once('.') else { return false };
    matches!(kind, "asset" | "logo" | "favicon" | "background")
        && hash.len() == 16
        && hash.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
        && (2..=5).contains(&ext.len())
        && ext.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

/// Python's `str.isspace()` for `strip()`.
fn py_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

/// Python's `repr()` of a string.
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

fn check_url(value: &str, node: &Node) -> Result<(), CssRejected> {
    let value = value.trim_matches(py_space);
    if value.starts_with('#') || value.to_lowercase().starts_with("data:") || local_url(value) {
        return Ok(());
    }
    Err(CssRejected(format!(
        "{}: url({}) is not allowed. Upload the file under Settings → Themes and CSS → Files for CSS and use its /media/ address.",
        node.where_(),
        py_repr(value)
    )))
}

fn walk(nodes: &[Node]) -> Result<(), CssRejected> {
    for node in nodes {
        match &node.kind {
            Kind::Error(message) => return Err(CssRejected(format!("{}: {message}", node.where_()))),
            Kind::AtKeyword(name) if BLOCKED_AT_RULES.contains(&ascii_lower(name).as_str()) => {
                return Err(CssRejected(format!("{}: @{} is not allowed.", node.where_(), ascii_lower(name))));
            }
            Kind::Url(value) => check_url(value, node)?,
            Kind::Function(name, args) => {
                let lower = ascii_lower(name);
                if URL_FUNCTIONS.contains(&lower.as_str()) {
                    let args: Vec<Node> = args.iter().filter(|a| a.kind != Kind::Whitespace).cloned().collect();
                    let Some(Node { kind: Kind::Str(value), .. }) = args.first() else {
                        return Err(CssRejected(format!("{}: {lower}() needs an address.", node.where_())));
                    };
                    check_url(value, node)?;
                    walk(&args[1..])?;
                } else if IMAGE_FUNCTIONS.contains(&lower.as_str()) {
                    for arg in args {
                        if let Kind::Str(value) = &arg.kind {
                            check_url(value, arg)?;
                        }
                    }
                    walk(args)?;
                } else {
                    walk(args)?;
                }
            }
            Kind::Block(_, content) => walk(content)?,
            _ => {}
        }
    }
    Ok(())
}

/// The CSS to store ("" for none), or why it is refused.
pub fn check_css(text: Option<&str>) -> Result<String, CssRejected> {
    let text = text.unwrap_or_default().replace("\r\n", "\n");
    let text = text.trim_matches(py_space).to_owned();
    if text.len() > MAX_CSS_BYTES {
        return Err(CssRejected(format!("CSS must be at most {} KB.", MAX_CSS_BYTES / 1024)));
    }
    if text.contains('\0') {
        return Err(CssRejected("CSS may not contain NUL characters.".into()));
    }
    let normalized = text.replace("\r\n", "\n").replace(['\r', '\u{c}'], "\n");
    let tokens = Tokenizer { css: normalized.chars().collect() }.tokenize();
    for rule in parse_stylesheet(tokens) {
        match rule {
            Rule::Error(node) => walk(std::slice::from_ref(&node))?,
            Rule::At { lower, line, column, prelude, content } => {
                if BLOCKED_AT_RULES.contains(&lower.as_str()) {
                    return Err(CssRejected(format!("line {line}, column {column}: @{lower} is not allowed.")));
                }
                walk(&prelude)?;
                walk(content.as_deref().unwrap_or_default())?;
            }
            Rule::Qualified { prelude, content } => {
                walk(&prelude)?;
                walk(&content)?;
            }
        }
    }
    Ok(text)
}

const ACCENT_TOKENS: [&str; 2] = ["accent", "accent-text"];
const BUTTON_TOKENS: [&str; 2] = ["button", "button-text"];

/// `:root` overrides for the -light/-dark tokens in app.css. Values are
/// pre-validated hex. A scheme that sets an accent token but no button token
/// keeps its buttons in its accent.
pub fn palette_css(palette: &Value) -> String {
    let mut lines = Vec::new();
    for scheme in ["light", "dark"] {
        let Some(colors) = palette.get(scheme).and_then(Value::as_object) else { continue };
        let mut sorted: Vec<(&String, &Value)> = colors.iter().collect();
        sorted.sort_by_key(|(k, _)| k.as_str());
        for (token, color) in sorted {
            lines.push(format!("  --{token}-{scheme}: {};", color.as_str().unwrap_or_default()));
        }
        let has = |tokens: &[&str]| tokens.iter().any(|t| colors.contains_key(*t));
        if has(&ACCENT_TOKENS) && !has(&BUTTON_TOKENS) {
            for (button, accent) in BUTTON_TOKENS.iter().zip(ACCENT_TOKENS) {
                lines.push(format!("  --{button}-{scheme}: var(--{accent}-{scheme});"));
            }
        }
    }
    if lines.is_empty() { String::new() } else { format!(":root {{\n{}\n}}\n", lines.join("\n")) }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refused(css: &str) -> String {
        check_css(Some(css)).unwrap_err().0
    }

    #[test]
    fn allowed() {
        for css in [
            "a { color: red }",
            "a { background: url(/media/asset-0123456789abcdef.png) }",
            "a { background: url( '#f' ) }",
            "a { background: url(data:image/png;base64,AAAA) }",
            "@media (min-width: 1px) { a { color: red } }",
            "a { background: image-set('/media/logo-0123456789abcdef.png' 1x) }",
            "a{}b{}",
        ] {
            assert!(check_css(Some(css)).is_ok(), "{css}");
        }
    }

    #[test]
    fn refusals_like_tinycss2() {
        assert_eq!(refused("@import 'x.css';"), "line 1, column 1: @import is not allowed.");
        assert_eq!(refused("a { @IMPORT x }"), "line 1, column 5: @import is not allowed.");
        assert_eq!(refused("a {}\n  b { background: url(http://x/y) }"),
            "line 2, column 19: url('http://x/y') is not allowed. Upload the file under Settings → Themes and CSS → Files for CSS and use its /media/ address.");
        assert_eq!(refused("a { b: \\75 rl(http://x) }"),
            "line 1, column 8: url('http://x') is not allowed. Upload the file under Settings → Themes and CSS → Files for CSS and use its /media/ address.");
        assert_eq!(refused("a { b: src(x) }"), "line 1, column 8: src() needs an address.");
        assert!(check_css(Some("a { color: red")).is_ok());
        assert_eq!(refused("a ) {}"), "line 1, column 3: Unmatched )");
        assert_eq!(refused("a { b: 'x\n' }"), "line 1, column 8: Bad string token");
        assert_eq!(refused("a"), "line 1, column 1: EOF reached before {} block for a qualified rule.");
        assert_eq!(refused("x\0"), "CSS may not contain NUL characters.");
    }

    #[test]
    fn palettes() {
        let p = serde_json::json!({"light": {"accent": "#fff", "bg": "#000"}, "dark": {"button": "#111", "accent": "#222"}});
        assert_eq!(
            palette_css(&p),
            ":root {\n  --accent-light: #fff;\n  --bg-light: #000;\n  --button-light: var(--accent-light);\n  --button-text-light: var(--accent-text-light);\n  --accent-dark: #222;\n  --button-dark: #111;\n}\n"
        );
        assert_eq!(palette_css(&Value::Null), "");
    }
}
