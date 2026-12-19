# Run from the repo root:
#   uv run --project backend python core/tests/fixtures/make_markdown_golden.py backend/tests core/tests/fixtures/markdown_golden.json
"""Write core/tests/fixtures/markdown_golden.json: the Python core's
`enc0re.markdown.render` for Markdown taken from the backend's tests plus the
cases below."""
import ast, json, pathlib, sys

from enc0re.markdown import render

tests = pathlib.Path(sys.argv[1])
sources = set()
for f in ["test_tools.py", "test_forum.py", "test_markdown.py"]:
    p = tests / f
    if not p.exists():
        continue
    for node in ast.walk(ast.parse(p.read_text())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            if 1 <= len(s) <= 2000 and any(c in s for c in "*_#`[]<>|~\n-"):
                sources.add(s)
cases = [
    "", "   ", "plain", "**bold** and *em* and _em_ and __strong__", "~~gone~~ and ~one~",
    "# H1\n## H2\n### H3\n#### H4\n##### H5\n###### H6\n####### seven",
    "Setext\n===\n\nTwo\n---", "a\nb", "a  \nb", "a\\\nb", "---", "***", "- - -",
    "- one\n- two\n  - nested\n- three", "1. one\n2. two", "3. three\n4. four", "1) paren", "- [ ] task\n- [x] done",
    "* loose\n\n* list", "> quote\n> more\n\n>> nested", "`code` and ``co`de``", "```\nfenced\n```",
    "```python\nprint('x')\n```", "~~~\ntilde\n~~~", "    indented code", "\tTab code",
    "[link](https://example.com)", "[link](https://example.com \"Title\")", "[x](http://a.b/c?d=e&f=g)",
    "[bad](javascript:alert(1))", "[mail](mailto:a@b.c)", "[ftp](ftp://x.y)", "[rel](/relative/path)",
    "[ref][1]\n\n[1]: https://example.com", "<https://auto.link>", "<a@b.c>", "https://bare.example.com",
    "![image](https://example.com/x.png)", "![alt *em*](x.png \"t\")",
    "<b>raw</b> <script>alert(1)</script>", "<div>\nblock html\n</div>", "<!-- comment -->", "a <span>x</span> b",
    "&amp; &lt; &copy; &#35; &#x22; &bogus;", "5 < 6 > 4 & \"quotes\" 'single'",
    "| a | b |\n|---|---|\n| 1 | 2 |", "| left | center | right |\n|:--|:-:|--:|\n| a | b | c |",
    "a | b\n- | -\n1 | 2", "| a |\n|---|\n| `x|y` |", "|a|b|\n|-|-|\n|1|", "| a | b |\n|---|\n| 1 | 2 |",
    "\\*not em\\* \\# \\[x\\]", "*a **b** c*", "***both***", "**unclosed", "_snake_case_word_", "foo*bar*baz",
    "Line one\n\n\n\nLine two", "  leading spaces", "trailing spaces   ", "unicode: é ñ 日本 😀 \u00a0nbsp",
    "zero\u200bwidth", "a\r\nb\r\n", "a\rb", "\x00null", "<", ">", "&", "[", "[]()", "[a]()", "[](x)",
    "* * *\n- a\n+ b", "1. a\n\n   para\n2. b", "- a\n\n      code in list", "> - quote list\n> 1. x",
    "Term\n: definition", "Footnote[^1]\n\n[^1]: note", "==mark== ++ins++ H~2~O x^2^", ":smile:",
    "<details><summary>s</summary>x</details>", "<a href=\"https://x.y\" onclick=\"z\">a</a>",
    "[x](<https://a.b/with space>)", "[x](https://a.b/(paren))", "[x](  https://a.b  )",
    "[x](HTTPS://EXAMPLE.COM)", "[x](data:text/html,hi)", "[x](#anchor)", "[x](?q=1)",
    "# heading with `code` and [link](https://x.y)", "#not heading", "#\tTab heading", "  # indented heading",
    "```\nunclosed fence", "``` js\nspaced info\n```", "````\n```\n````", "1. a\n1. b\n1. c", "0. zero", "123456789. big",
    "- a\n-\n- c", "\n\n\nleading newlines", "x\n\n- list after para", "para\n- list directly", "para\n1. ol directly",
    "para\n2. ol not one", "a *b\nc* d", "**a\n\nb**", "`a\nb`", "<p>para tag</p>", "<table><tr><td>x</td></tr></table>",
    "| a | b |\n| --- | --- |\n| <b>x</b> | **y** |", "| a |\n| :-: |\n| b |\n\npara",
    "Some text\n| a | b |\n|---|---|\n| 1 | 2 |",
    "- item with | pipe", "a ~~b~~ ~~~c~~~", "~~a\nb~~", "***\n---\n___", "_ _ _", "- \n  x",
]
out = [{"source": s, "html": render(s)} for s in sorted(sources) + cases]
pathlib.Path(sys.argv[2]).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
print(len(out), "cases")
