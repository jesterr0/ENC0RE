"""Every component's <style> sits in `@layer components` (docs/operating/theming.md).

Site, theme and personal CSS are unlayered, so they beat any built-in rule that
is layered, whatever its selector. A component style left outside the layer
would carry Svelte's extra class of specificity and beat custom CSS again.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"
STYLE = re.compile(r"<style([^>]*)>(.*?)</style>", re.S)
LAYER_ORDER = "@layer properties, theme, base, components, utilities;"


def top_level(css: str) -> list[str]:
    """The top-level rules of a stylesheet, comments and quoted text ignored."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules, depth, start, quote = [], 0, 0, ""
    for i, ch in enumerate(css):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                rules.append(css[start : i + 1].strip())
                start = i + 1
        elif ch == ";" and depth == 0:
            rules.append(css[start : i + 1].strip())
            start = i + 1
    rest = css[start:].strip()
    return rules + ([rest] if rest else [])


def problems(svelte: str) -> list[str]:
    out = []
    for attrs, css in STYLE.findall(svelte):
        rules = top_level(css)
        if attrs.strip():
            out.append(f"<style{attrs}> has attributes")
        if len(rules) != 1 or not re.match(r"@layer\s+components\s*\{", rules[0]):
            out.append("rules outside `@layer components { … }`")
    return out


def test_every_component_style_is_in_the_components_layer():
    bad = {}
    files = 0
    for path in sorted(SRC.rglob("*.svelte")):
        found = problems(path.read_text("utf-8"))
        files += "<style" in path.read_text("utf-8")
        if found:
            bad[str(path.relative_to(ROOT))] = found
    assert files, "found no component styles; is the path right?"
    assert not bad, (
        "Put each <style> block's rules inside `@layer components { … }` "
        f"(docs/operating/theming.md, 'Writing styles inside the app'): {bad}"
    )


def test_the_check_catches_what_it_should():
    ok = "<style>\n\t/* note */\n\t@layer components {\n\t\t.a { color: red; }\n\t\t@media (x) { .b { top: 0 } }\n\t}\n</style>"
    assert problems(ok) == []
    assert problems("<style>\n\t.a { color: red; }\n</style>")
    assert problems("<style>\n\t@layer components { .a { top: 0 } }\n\t.b { top: 0 }\n</style>")
    assert problems("<style>\n\t:global(body) { margin: 0 }\n</style>")
    assert problems("<style lang='scss'>\n\t@layer components { .a { top: 0 } }\n</style>")
    assert problems("<p>no styles here</p>") == []


def test_the_layer_order_is_declared_before_any_stylesheet():
    html = (SRC / "app.html").read_text("utf-8")
    assert LAYER_ORDER in html
    assert html.index(LAYER_ORDER) < html.index("%sveltekit.head%")
