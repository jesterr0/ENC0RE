# Run from the repo root:
#   uv run --project backend python core/tests/fixtures/make_parser_golden.py backend/tests core/tests/fixtures/parser_golden.json
"""Write core/tests/fixtures/parser_golden.json: the Python parser's output for
release names taken from the backend's tests, under several profiles."""
import ast, json, pathlib, sys

from enc0re.matching.parser import evidence_for, PARSER_VERSION
from enc0re.variants import ATTRIBUTE_PRESETS, QUALIFIER_PRESETS, AttributeDef

tests = pathlib.Path(sys.argv[1])
names = set()
for f in ["test_parser.py", "test_match.py", "test_qualifiers.py", "test_attribute_aliases.py", "test_ingest.py", "test_request_matching.py", "test_review.py"]:
    p = tests / f
    if not p.exists():
        continue
    for node in ast.walk(ast.parse(p.read_text())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            if 6 <= len(s) <= 200 and "\n" not in s and (("." in s or " " in s) and any(t in s.lower() for t in ("1080", "2160", "720", "grp", "s0", "season", "web", "bluray", "cut", "4k", "remux", "hdr"))):
                names.add(s)
extra = [
    "Movie.Title.2019.2160p.WEB-DL.DDP5.1.Atmos.HDR10+.HEVC-GRP",
    "Show Name S01E01 Pilot 1080p", "Movie (2020) [1080p] [WEBRip] [5.1] [YTS.MX]",
    "The.Movie.1999.REMASTERED.1080p.BluRay.x264-GRP", "Movie.Title.2001.Open.Matte.1080p.WEB-DL-GRP",
    "Movie.Title.2001.Directors.Definitive.Cut.1080p-GRP", "Movie.Title.2001.Criterion.Collection.1080p-GRP",
    "Amélie.2001.1080p.BluRay-GRP", "Fast & Furious 2009 1080p WEB-DL-GRP", "Show.S2024.1080p.WEB-DL-GRP",
    "Show.Season 2023.720p-GRP", "Show.s01-03.1080p-GRP", "show.S1.e2.1080p", "Show 10x101 720p", "Movie.8K.Scan.2160p-GRP",
    "Movie.UHD.4K.BluRay-GRP", "Movie.2020.HDR10P.2160p-GRP", "Movie.2020.HDR.10.2160p", "Movie.2020.DV.HDR10+.2160p-GRP",
    "Movie.2020.SDR.1080p.Atmos-GRP", "Movie-GRP", "NoGroupHere", "Movie.2020.1080p.WEB-DL-DL", "Movie.2020.1080p.x264-",
    "Movie.2020.1080p.BDRemux-GRP.mkv", "Movie.2020.1080p.Blu-ray.DVD9-GRP (1)", "  spaced name 1080p  ",
    "Movie.2020.Uncensored.1080p-GRP", "Movie.2020.Fan.Edit.1080p-GRP", "Movie 2020 Theatrical Cut IMAX 2160p-GRP",
    "Movie.2020.Collector's.Edition.1080p-GRP", "Movie.2020.Collectors.Edition.1080p-GRP", "Show.S01.İstanbul.1080p-GRP",
]
names.update(extra)

audio = AttributeDef.model_validate({"key": "audio", "label": "Audio", "values": [
    {"key": "atmos", "label": "Atmos", "aliases": ["DDP5.1 Atmos"]}, {"key": "dts", "label": "DTS-HD MA", "aliases": ["DTS HD"]}]})
configs = {
    "plain": {"qualifiers": [], "attributes": [], "titles": []},
    "presets": {"qualifiers": QUALIFIER_PRESETS, "attributes": [*ATTRIBUTE_PRESETS, audio], "titles": []},
    "titled": {"qualifiers": QUALIFIER_PRESETS, "attributes": ATTRIBUTE_PRESETS,
               "titles": ["Hunting Season", "South Park: Bigger, Longer & Uncut", "Movie Title", "Show Name", "Fast & Furious"]},
}
adapters = [None, {"resolution": "720p", "scope": "movie"}, {"scope": "season", "season": 3},
            {"attributes": {"cut": ["extended", "directors"]}, "group": "X"}, {"scope": "multi_season", "season": 2},
            {"dynamic_range": ["dv"], "episode": 4}]
cases = []
for name in sorted(names):
    for cname, cfg in configs.items():
        for i, adapter in enumerate(adapters if cname == "plain" else [None]):
            ev = evidence_for(name, adapter, cfg["qualifiers"], cfg["titles"], cfg["attributes"])
            cases.append({"name": name, "config": cname, "adapter": adapter, "evidence": ev.to_json()})
out = {
    "parser_version": PARSER_VERSION,
    "configs": {k: {"qualifiers": [q.model_dump() for q in v["qualifiers"]],
                    "attributes": [a.model_dump() for a in v["attributes"]], "titles": v["titles"]}
                for k, v in configs.items()},
    "cases": cases,
}
pathlib.Path(sys.argv[2]).write_text(json.dumps(out, indent=0, ensure_ascii=False) + "\n")
print(len(names), "names,", len(cases), "cases")
