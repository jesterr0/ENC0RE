"""docs/operating/configuration.md lists every environment variable and instance setting (4.5).

Variables come from the Config model, direct environment reads, Docker build
arguments, the deployment scripts, and Compose and its example configuration.
Extension settings are declared by each extension.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from enc0re.config import Config
from enc0re.settings import DEFAULTS

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "operating" / "configuration.md").read_text("utf-8")
ENV_READ = re.compile(r"(?:environ(?:\.get\(|\[)|getenv\()\s*[\"'](ENC0RE_[A-Z0-9_]+)")
# Defaults that depend on where the code runs; the doc explains them in words.
PATH_DEFAULTS = {"frontend_dir", "media_dir", "docs_dir"}

sys.path.insert(0, str(ROOT / "adapters" / "reference" / "src"))
import enc0re_reference_adapter  # noqa: E402


def section(heading: str) -> str:
    start = DOC.index(f"\n## {heading}\n")
    end = DOC.find("\n## ", start + 1)
    return DOC[start : end if end != -1 else None]


def rows(text: str) -> dict[str, str]:
    """First backticked name of each table row -> its second cell (the default)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\| `([^`]+)` \| (.*?) \|", line)
        if m:
            out[m[1]] = m[2]
    return out


ENV_ROWS = rows(section("Environment variables"))
SETTING_ROWS = rows(section("Instance settings"))


def used_variables() -> set[str]:
    names = {f"ENC0RE_{name.upper()}" for name in Config.model_fields}
    for folder in ("backend/src", "backend/tests", "scripts"):
        for path in (ROOT / folder).rglob("*.py"):
            names.update(ENV_READ.findall(path.read_text()))
    for name in ("compose.yaml", "deploy/compose.shared-catalog.yaml"):
        names |= set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", (ROOT / name).read_text()))
    role_script = (ROOT / "deploy" / "tmdb-readonly-role.sh").read_text()
    names.update(re.findall(r"\$\{?(ENC0RE_[A-Z0-9_]+)", role_script))
    names.update(re.findall(r"^ARG (ENC0RE_[A-Z0-9_]+)", (ROOT / "Dockerfile").read_text(), re.M))
    example = (ROOT / ".env.example").read_text()
    names |= set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", example, re.M))
    return names


def test_every_variable_is_documented():
    missing = used_variables() - set(ENV_ROWS)
    assert not missing, f"add to docs/operating/configuration.md: {sorted(missing)}"


def test_no_unknown_or_extension_variables_documented():
    stale = set(ENV_ROWS) - used_variables()
    assert not stale, f"documented but not used: {sorted(stale)}"
    extension_vars = {f["name"] for f in enc0re_reference_adapter.EXTENSION["config"]}
    assert not extension_vars & set(re.findall(r"ENC0RE_[A-Z0-9_]+", DOC))
    # docs/extensions/index.md promises the core never takes the reference adapter's names.
    assert not extension_vars & used_variables()


def test_reference_adapter_variables_are_documented():
    adapter = ROOT / "adapters" / "reference"
    used = {f["name"] for f in enc0re_reference_adapter.EXTENSION["config"]}
    for path in (adapter / "src").rglob("*.py"):
        used.update(ENV_READ.findall(path.read_text()))
    assert used == set(rows((adapter / "README.md").read_text()))


def _env_default(value) -> str:
    if isinstance(value, bool):
        return f"`{str(value).lower()}`"
    if value == "":
        return "(empty)"
    return f"`{value:g}`" if isinstance(value, float) else f"`{value}`"


def test_variable_defaults_match_the_code():
    for name, field in Config.model_fields.items():
        if name in PATH_DEFAULTS:
            continue
        cell = ENV_ROWS[f"ENC0RE_{name.upper()}"]
        assert cell == _env_default(field.default), (name, cell)


def test_every_setting_is_documented_with_its_default():
    assert set(SETTING_ROWS) == set(DEFAULTS)
    for key, default in DEFAULTS.items():
        assert SETTING_ROWS[key] == f"`{json.dumps(default)}`", (key, SETTING_ROWS[key])
