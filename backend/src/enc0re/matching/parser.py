"""Default release-name parser: raw name -> normalized evidence.

The parser only reports what the name says. It never guesses a value the
name doesn't contain (no "sdr" because no HDR token was found; no "movie"
because no season marker was found). Missing facts are filled later from the
variant profile's attribute defaults, or the sighting goes to review.

Every value of the variant profile is found by its label and aliases, matched
as whole words. Qualifiers (cuts, extras) use only those: they replace the
built-in patterns for their key. Attributes keep the built-in patterns for
res, dr, source and cut, which know things an alias can't ("4K Remastered
1080p" is 1080p); the profile's spellings count when the built-in patterns
find no value the profile has, so a manager can add "SDR" or a whole new
attribute ("Audio: Atmos") without code.

Adapter-supplied evidence wins over the parser, field by field (`merge`).
Bump PARSER_VERSION whenever the output for some name changes, then run
`enc0re reparse` so stored sightings are matched again.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from enc0re.variants import AttributeDef, QualifierDef, ValueDef, alias_words

PARSER_VERSION = 3

# Profile attribute keys the parser fills (docs/reference/contracts/release-source.md).
RES, DR, CUT, EXTRA, SOURCE = "res", "dr", "cut", "extra", "source"
# Contract evidence field -> profile attribute key.
NAMED_FIELDS = {"resolution": RES, "dynamic_range": DR, "cut": CUT, "extra": EXTRA}


@dataclass
class Evidence:
    group: str | None = None
    scope: str | None = None  # movie | season | episode | multi_season | None (unknown)
    season: int | None = None
    episode: int | None = None
    # attribute key -> candidate values. Several candidates mean "one of these".
    attributes: dict[str, list[str]] = field(default_factory=dict)
    parser_version: int = PARSER_VERSION

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- tokens

_EXTENSION = re.compile(r"\.(mkv|mp4|avi|m2ts|ts|iso|nzb|torrent)$", re.I)
# Trailing site tags such as "[rartv]" or "(1)".
_TRAILING_TAG = re.compile(r"\s*[\[(][^\])]*[\])]\s*$")
_SEPARATORS = re.compile(r"[\s._]+")

# Pixel heights name the encode. Loose markers (4K, 8K, UHD) count only when
# no pixel height is given: "1080p UHD BluRay" and "4K Remastered 1080p" are
# 1080p encodes.
_RESOLUTION = [
    (re.compile(r"(?<![a-z0-9])4320p(?![a-z0-9])", re.I), "4320p"),
    (re.compile(r"(?<![a-z0-9])2160p(?![a-z0-9])", re.I), "2160p"),
    (re.compile(r"(?<![a-z0-9])1080p(?![a-z0-9])", re.I), "1080p"),
    (re.compile(r"(?<![a-z0-9])720p(?![a-z0-9])", re.I), "720p"),
    (re.compile(r"(?<![a-z0-9])576p(?![a-z0-9])", re.I), "576p"),
    (re.compile(r"(?<![a-z0-9])480p(?![a-z0-9])", re.I), "480p"),
]
_LOOSE_RESOLUTION = [
    (re.compile(r"(?<![a-z0-9])8k(?![a-z0-9])", re.I), "4320p"),
    (re.compile(r"(?<![a-z0-9])(4k|uhd)(?![a-z0-9])", re.I), "2160p"),
]
# "4K Remastered", "4K Restoration", "8K Scan": how the film was mastered, not
# the encode's resolution.
_MASTERING = re.compile(
    r"(?<![a-z0-9])[48]k\s+(remaster(ed)?|restor(ed|ation)|scan)(?![a-z0-9])", re.I
)
_DYNAMIC_RANGE = [
    (re.compile(r"(?<![a-z0-9])(dv|dovi|dolby[ .]?vision)(?![a-z0-9])", re.I), "dv"),
    (re.compile(r"(?<![a-z0-9])hdr10(\+|plus|p)(?![a-z0-9])", re.I), "hdr10plus"),
    (re.compile(r"(?<![a-z0-9])hdr(10)?(?![a-z0-9+])", re.I), "hdr"),
    (re.compile(r"(?<![a-z0-9])hlg(?![a-z0-9])", re.I), "hlg"),
]
_CUT = [
    (re.compile(r"(?<![a-z0-9])extended(?![a-z0-9])", re.I), "extended"),
    (re.compile(r"(?<![a-z0-9])directors?'?s?[ .]?cut(?![a-z0-9])", re.I), "directors"),
    (re.compile(r"(?<![a-z0-9])theatrical(?![a-z0-9])", re.I), "theatrical"),
    (re.compile(r"(?<![a-z0-9])unrated(?![a-z0-9])", re.I), "unrated"),
    (re.compile(r"(?<![a-z0-9])uncut(?![a-z0-9])", re.I), "uncut"),
    (re.compile(r"(?<![a-z0-9])imax(?![a-z0-9])", re.I), "imax"),
]
_SOURCE = [
    (re.compile(r"(?<![a-z0-9])remux(?![a-z0-9])", re.I), "remux"),
    (re.compile(r"(?<![a-z0-9])(blu-?ray|bdrip|brrip|bdremux)(?![a-z0-9])", re.I), "bluray"),
    (re.compile(r"(?<![a-z0-9])web-?rip(?![a-z0-9])", re.I), "webrip"),
    (re.compile(r"(?<![a-z0-9])(web-?dl|web)(?![a-z0-9])", re.I), "webdl"),
    (re.compile(r"(?<![a-z0-9])hdtv(?![a-z0-9])", re.I), "hdtv"),
    (re.compile(r"(?<![a-z0-9])dvd(rip|5|9)?(?![a-z0-9])", re.I), "dvd"),
]

_MULTI_SEASON = re.compile(
    r"(?<![a-z0-9])(s\d{1,4}\s*-\s*s?\d{1,4}|s\d{1,4}s\d{1,4}|seasons?\s*\d{1,4}\s*-\s*\d{1,4}"
    r"|complete\s+series)(?![a-z0-9])",
    re.I,
)
_EPISODE = re.compile(r"(?<![a-z0-9])s(\d{1,4})\s*e(\d{1,4})", re.I)
_CROSS_EPISODE = re.compile(r"(?<![a-z0-9x])(\d{1,2})x(\d{2,3})(?![a-z0-9])", re.I)
# "Season" followed by a year is a title ("Hunting Season 2025"), not a season.
_SEASON = re.compile(
    r"(?<![a-z0-9])(?:s(\d{1,4})|season\s*(?!(?:19|20)\d{2}(?!\d))(\d{1,4}))(?![a-z0-9])", re.I
)
# Daily shows: a full date in the name marks one episode.
_DATE = re.compile(r"(?<![0-9])(19|20)\d{2}[ .-](0[1-9]|1[0-2])[ .-](0[1-9]|[12]\d|3[01])(?![0-9])")

# Words that rate a cut rather than name one. Next to another value of the
# same qualifier they describe it: "Unrated Director's Cut" is the Director's
# Cut. Alone they are the value. A profile value spelled with the whole
# phrase ("Unrated Director's Cut") still wins, as the longest spelling.
RATING_WORDS = frozenset({"unrated", "uncut", "uncensored"})

# Tokens that can sit before the group tag in the last dotted segment
# ("WEB-DL-GRP", "x264-GRP"), so "DL" in "WEB-DL" is not taken for a group.
_NOT_GROUP = {"dl", "web", "rip", "ray", "hd", "ma", "x", "es", "audio"}


def _clean(raw: str) -> str:
    name = raw.strip()
    name = _EXTENSION.sub("", name)
    while _TRAILING_TAG.search(name):
        name = _TRAILING_TAG.sub("", name)
    return name


def _group(name: str) -> str | None:
    last = _SEPARATORS.split(name)[-1]
    parts = last.split("-")
    if len(parts) < 2:
        return None
    rest = parts[1:]
    while rest and rest[0].lower() in _NOT_GROUP:
        rest = rest[1:]
    group = "-".join(rest).strip()
    return group or None


def _words(text: str) -> list[str]:
    return alias_words(text.replace("&", " and ")).split()


def _after_title(text: str, titles: Sequence[str]) -> str:
    """The name without a leading title (the longest of `titles` it starts with).

    The title is not read for tags: "South Park: Bigger, Longer & Uncut" names
    no cut and "Hunting Season" no season. Titles come from the catalog once
    the matcher knows the release's title; a name that doesn't start with one
    is read whole.
    """
    tokens = text.split(" ")
    skip = 0
    for title in titles:
        want = _words(title or "")
        have: list[str] = []
        i = 0
        while want and i < len(tokens) and len(have) < len(want):
            have += _words(tokens[i])
            i += 1
        if want and have == want and i < len(tokens):
            skip = max(skip, i)
    return " ".join(tokens[skip:])


def _resolutions(text: str) -> list[str]:
    if found := _all(_RESOLUTION, text):
        return found
    return _all(_LOOSE_RESOLUTION, _MASTERING.sub(" ", text))


def _drop_ratings(found: dict[str, set[str]]) -> list[str]:
    """Values in the order given, without rating words when another value is named."""
    named = [v for v, spellings in found.items() if not spellings <= RATING_WORDS]
    return named if named and len(named) < len(found) else list(found)


def _all(patterns, text: str) -> list[str]:
    found: list[str] = []
    for pattern, value in patterns:
        if pattern.search(text) and value not in found:
            found.append(value)
    return found


def _scope(text: str) -> tuple[str | None, int | None, int | None]:
    if _MULTI_SEASON.search(text):
        return "multi_season", None, None
    if m := _EPISODE.search(text):
        return "episode", int(m.group(1)), int(m.group(2))
    if m := _CROSS_EPISODE.search(text):
        return "episode", int(m.group(1)), int(m.group(2))
    seasons = {int(a or b) for a, b in _SEASON.findall(text)}
    if len(seasons) > 1:
        return "multi_season", None, None
    if seasons:
        return "season", seasons.pop(), None
    if _DATE.search(text):
        return "episode", None, None
    return None, None, None


def _spelled_values(values: Sequence[ValueDef], words: str) -> list[str]:
    """Values whose label or alias appears as whole words, longest spelling
    first; a matched stretch can't also match a shorter spelling inside it.
    Rating words give way to a named value (`RATING_WORDS`)."""
    spellings = sorted(
        ((alias_words(s), v.key) for v in values for s in [v.label, *v.aliases]),
        key=lambda pair: -len(pair[0]),
    )
    text = f" {words} "
    found: dict[str, set[str]] = {}
    for spelling, value in spellings:
        needle = f" {spelling} "
        if spelling and needle in text:
            text = text.replace(needle, " | ")
            found.setdefault(value, set()).add(spelling)
    # In the profile's order, like the built-in lists.
    return _drop_ratings({v.key: found[v.key] for v in values if v.key in found})


def parse(
    raw_name: str,
    qualifiers: Sequence[QualifierDef] = (),
    titles: Sequence[str] = (),
    attributes: Sequence[AttributeDef] = (),
) -> Evidence:
    """Evidence from a release name; `qualifiers` and `attributes` from the
    current profile, `titles` the catalog's names for the release's title,
    when known."""
    name = _clean(raw_name)
    # Matching runs on a space-separated copy; "HDR10+" keeps its plus.
    text = _after_title(_SEPARATORS.sub(" ", name), titles)
    scope, season, episode = _scope(text)
    sources = _all(_SOURCE, text)
    if "remux" in sources:
        sources = ["remux"]  # "BluRay REMUX" is a remux
    built_in = {
        RES: _resolutions(text),
        DR: _all(_DYNAMIC_RANGE, text),
        CUT: _drop_ratings({v: {v} for v in _all(_CUT, text)}),
        SOURCE: sources,
    }
    for qualifier in qualifiers:
        built_in.pop(qualifier.key, None)
    found = {key: values for key, values in built_in.items() if values}
    words = alias_words(text)
    for attr in attributes:
        if any(v in {x.key for x in attr.values} for v in found.get(attr.key, [])):
            continue
        if values := _spelled_values(attr.values, words):
            found[attr.key] = values
    for qualifier in qualifiers:
        if values := _spelled_values(qualifier.values, words):
            found[qualifier.key] = values
    return Evidence(
        group=_group(name), scope=scope, season=season, episode=episode, attributes=found
    )


def _as_list(value: Any) -> list[str]:
    return list(value) if isinstance(value, list) else [value]


def merge(parsed: Evidence, adapter: dict[str, Any] | None) -> Evidence:
    """Apply adapter evidence (contract shape) over the parser's, field by field."""
    if not adapter:
        return parsed
    out = Evidence(
        group=parsed.group,
        scope=parsed.scope,
        season=parsed.season,
        episode=parsed.episode,
        attributes={k: list(v) for k, v in parsed.attributes.items()},
    )
    for name in ("group", "scope", "season", "episode"):
        if adapter.get(name) is not None:
            setattr(out, name, adapter[name])
    if "scope" in adapter and adapter["scope"] in ("movie", "multi_season"):
        # An explicit scope overrides season/episode numbers the parser found.
        if "season" not in adapter:
            out.season = None
        if "episode" not in adapter:
            out.episode = None
    elif adapter.get("scope") == "season" and "episode" not in adapter:
        out.episode = None
    for name, key in NAMED_FIELDS.items():
        if adapter.get(name) is not None:
            out.attributes[key] = _as_list(adapter[name])
    for key, value in (adapter.get("attributes") or {}).items():
        out.attributes[key] = _as_list(value)
    return out


def evidence_for(
    raw_name: str,
    adapter: dict[str, Any] | None,
    qualifiers: Sequence[QualifierDef] = (),
    titles: Sequence[str] = (),
    attributes: Sequence[AttributeDef] = (),
) -> Evidence:
    return merge(parse(raw_name, qualifiers, titles, attributes), adapter)
