//! Markdown for written text: tools, changelogs and forum posts (the Python
//! core's `enc0re.markdown`).
//!
//! CommonMark plus tables and strikethrough, raw HTML off, then cleaned to a
//! fixed list of tags. No images: `![alt](url)` reads as "!" and a link. Links
//! get rel="noopener noreferrer nofollow". The Python core renders with
//! markdown-it-py and cleans with nh3, which wraps `ammonia`, so the cleaning
//! here is the same library; `core/tests/fixtures/markdown_golden.json` holds
//! the Python core's output for the unit test.

use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

use markdown_it::MarkdownIt;
use markdown_it::plugins::cmark::block::fence::CodeFence;
use markdown_it::plugins::{cmark, extra};

const TAGS: [&str; 26] = [
    "a", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "ol", "p", "pre", "s",
    "strong", "table", "tbody", "td", "th", "thead", "tr", "ul",
];

fn parser() -> &'static MarkdownIt {
    static PARSER: OnceLock<MarkdownIt> = OnceLock::new();
    PARSER.get_or_init(|| {
        let mut md = MarkdownIt::new();
        // cmark::add without the image rule.
        use cmark::{block, inline};
        inline::newline::add(&mut md);
        inline::escape::add(&mut md);
        inline::backticks::add(&mut md);
        inline::emphasis::add(&mut md);
        inline::link::add(&mut md);
        inline::autolink::add(&mut md);
        inline::entity::add(&mut md);
        block::code::add(&mut md);
        block::fence::add(&mut md);
        block::blockquote::add(&mut md);
        block::hr::add(&mut md);
        block::list::add(&mut md);
        block::reference::add(&mut md);
        block::heading::add(&mut md);
        block::lheading::add(&mut md);
        block::paragraph::add(&mut md);
        extra::tables::add(&mut md);
        extra::strikethrough::add(&mut md);
        md
    })
}

fn cleaner() -> &'static ammonia::Builder<'static> {
    static CLEANER: OnceLock<ammonia::Builder<'static>> = OnceLock::new();
    CLEANER.get_or_init(|| {
        let mut b = ammonia::Builder::default();
        b.tags(HashSet::from(TAGS))
            .clean_content_tags(HashSet::new())
            .generic_attributes(HashSet::new())
            .tag_attributes(HashMap::from([
                ("a", HashSet::from(["href", "title"])),
                ("ol", HashSet::from(["start"])),
                ("th", HashSet::from(["style"])),
                ("td", HashSet::from(["style"])),
            ]))
            .url_schemes(HashSet::from(["http", "https", "mailto"]))
            .link_rel(Some("noopener noreferrer nofollow"))
            // Table alignment only (the renderer writes style="text-align:…").
            .filter_style_properties(HashSet::from(["text-align"]));
        b
    })
}

/// Safe HTML for `source`. Empty text gives an empty string.
pub fn render(source: &str) -> String {
    if source.trim().is_empty() {
        return String::new();
    }
    let mut root = parser().parse(source);
    if !source.ends_with('\n') {
        // A fence left open at the end of the text runs to its last line;
        // markdown-it-py keeps that line without the newline the source lacks.
        root.walk_mut(|node, _| {
            let end = node.srcmap.map(|m| m.get_byte_offsets().1);
            if let (Some(end), Some(fence)) = (end, node.cast_mut::<CodeFence>()) {
                let last = fence.content.trim_end_matches('\n');
                let final_line = source.rsplit('\n').next().unwrap_or_default().trim();
                let closes = final_line.chars().count() >= fence.marker_len && final_line.chars().all(|c| c == fence.marker);
                if end == source.len() && !last.is_empty() && source.ends_with(last) && !closes {
                    fence.content.pop();
                }
            }
        });
    }
    // markdown-it-py writes no newline inside an empty block container.
    let html = root.render().replace("<blockquote>\n</blockquote>", "<blockquote></blockquote>");
    cleaner().clean(&html).to_string()
}

#[cfg(test)]
mod tests {
    use serde_json::Value;

    use super::render;

    #[test]
    fn matches_the_python_core() {
        let golden: Value = serde_json::from_str(include_str!("../tests/fixtures/markdown_golden.json")).unwrap();
        let mut failures = Vec::new();
        for case in golden.as_array().unwrap() {
            let source = case["source"].as_str().unwrap();
            let want = case["html"].as_str().unwrap();
            let got = render(source);
            if got != want {
                failures.push(format!("{source:?}\n  want {want:?}\n  got  {got:?}"));
            }
        }
        assert!(failures.is_empty(), "{} of {} differ:\n{}", failures.len(), golden.as_array().unwrap().len(), failures.join("\n"));
    }
}
