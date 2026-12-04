"""Markdown for written text: tools, changelogs and forum posts (members write those).

CommonMark plus tables and strikethrough, raw HTML off, then cleaned with nh3
to a fixed list of tags. No images (docs/scope/tools.md, decision 5): a
screenshot is a link. Links get rel="noopener noreferrer nofollow".
"""

from __future__ import annotations

from functools import lru_cache

import nh3
from markdown_it import MarkdownIt

TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "del",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "li",
    "ol",
    "p",
    "pre",
    "s",
    "strong",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}
ATTRIBUTES = {"a": {"href", "title"}, "ol": {"start"}, "th": {"style"}, "td": {"style"}}
SCHEMES = {"http", "https", "mailto"}


@lru_cache(maxsize=1)
def _parser() -> MarkdownIt:
    # Without the image rule, ![alt](url) reads as "!" and a link to the image.
    return (
        MarkdownIt("commonmark", {"html": False, "linkify": False})
        .enable(["table", "strikethrough"])
        .disable("image")
    )


def render(source: str) -> str:
    """Safe HTML for `source`. Empty text gives an empty string."""
    if not source.strip():
        return ""
    return nh3.clean(
        _parser().render(source),
        tags=TAGS,
        attributes=ATTRIBUTES,
        url_schemes=SCHEMES,
        link_rel="noopener noreferrer nofollow",
        # Table alignment only (markdown-it writes style="text-align:…").
        filter_style_properties={"text-align"},
    )
