"""Print the CHANGELOG part of a GitHub release's notes.

    python3 scripts/release_notes.py 0.9.0 --since 0.8.0 --repo jesterr0/ENC0RE

Every section from the version down to, but without, the last released one, so
versions that were tagged without a release aren't lost. Links into the
repository point at the tag: a release page can't resolve relative ones.
A pre-release (1.2.3-dev.1) without a section of its own gets Unreleased.
Exits with an error when the version has no section. Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
HEADING = re.compile(r"^## \[([^\]]+)\].*$", re.MULTILINE)
RELATIVE_LINK = re.compile(r"\]\((?![a-z][a-z0-9+.-]*:|#|/)([^)\s]+)\)")


def sections(text: str) -> dict[str, str]:
    """Version -> its section with the heading, newest first."""
    found = list(HEADING.finditer(text))
    ends = [m.start() for m in found[1:]] + [len(text)]
    return {m[1]: text[m.start() : end].strip() for m, end in zip(found, ends, strict=True)}


def notes(text: str, version: str, since: str | None) -> str:
    parts = sections(text)
    name = version
    if name not in parts and "-" in version:
        name = "Unreleased"
    if name not in parts:
        raise SystemExit(f"CHANGELOG.md has no section for {version}.")
    names = list(parts)
    start = names.index(name)
    end = names.index(since) if since in names else start + 1
    return "\n\n".join(parts[n] for n in names[start : max(end, start + 1)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tag", help="the release's tag, with or without a leading v")
    parser.add_argument("--since", default="", help="the last released tag")
    parser.add_argument("--repo", help="owner/name, to make links absolute")
    args = parser.parse_args()
    out = notes(
        CHANGELOG.read_text(encoding="utf-8"),
        args.tag.removeprefix("v"),
        args.since.removeprefix("v"),
    )
    if args.repo:
        base = f"https://github.com/{args.repo}/blob/{args.tag}"
        out = RELATIVE_LINK.sub(rf"]({base}/\1)", out)
    sys.stdout.write(out + "\n")


if __name__ == "__main__":
    main()
