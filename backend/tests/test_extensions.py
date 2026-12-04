"""Extension registration, compatibility checks and loading (milestone 4.3)."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from enc0re import events, extensions
from enc0re.cli import main
from enc0re.config import get_config
from enc0re.version import CONTRACTS

ADAPTER = Path(__file__).resolve().parents[2] / "adapters" / "reference" / "src"
sys.path.insert(0, str(ADAPTER))
import enc0re_reference_adapter  # noqa: E402

delivered: list[dict] = []


def fake_deliver(event: dict) -> None:
    delivered.append(event)


@dataclass
class Dist:
    name: str
    version: str


class FakeEP:
    def __init__(self, name, registration, version="1.2.3", dist="fake-ext"):
        self.name = name
        self.registration = registration
        self.dist = Dist(dist, version)
        self.loads = 0

    def load(self):
        self.loads += 1
        if isinstance(self.registration, Exception):
            raise self.registration
        return self.registration


def reg(**over):
    base = {
        "contract": "1.0",
        "name": "Test consumer",
        "capabilities": {
            "completion_consumer": {
                "contract": "1.0",
                "deliver": "tests.test_extensions:fake_deliver",
            }
        },
        "config": [
            {"name": "TEST_EXT_TOKEN", "type": "string", "secret": True, "required": True},
            {"name": "TEST_EXT_LIMIT", "type": "int"},
        ],
    }
    base.update(over)
    return base


@pytest.fixture
def installed(monkeypatch):
    """Replace the installed entry points; enable IDs with `enable(...)`."""
    eps: list[FakeEP] = []
    monkeypatch.setattr(extensions, "_entry_points", lambda: list(eps))

    def enable(*ids):
        monkeypatch.setenv("ENC0RE_EXTENSIONS", ",".join(ids))
        get_config.cache_clear()

    yield eps, enable
    monkeypatch.delenv("ENC0RE_EXTENSIONS", raising=False)
    get_config.cache_clear()


def test_supports_minor_is_additive_major_is_not():
    assert extensions.supports("1.0", ["1.0"]) == "1.0"
    assert extensions.supports("1.0", ["1.3"]) == "1.3"
    assert extensions.supports("1.2", ["1.1"]) is None
    assert extensions.supports("2.0", ["1.0"]) is None
    assert extensions.supports("1.0", ["1.0", "2.1"]) == "1.0"


def test_reference_adapter_registration_is_valid_and_compatible(monkeypatch):
    monkeypatch.setenv("ENC0RE_REFERENCE_EVENTS_FILE", "/tmp/x.jsonl")
    ext = extensions.parse_registration("reference", enc0re_reference_adapter.EXTENSION, "0.1.0")
    assert set(ext.capabilities) == {"release_source", "completion_consumer"}
    status = extensions.check_extension(ext)
    assert status.ok, status.problems
    assert extensions.load_target(ext.capabilities["completion_consumer"].target) is (
        enc0re_reference_adapter.consumer.deliver
    )


@pytest.mark.parametrize(
    ("ext_id", "registration", "message"),
    [
        ("Bad ID", reg(), "extension ID"),
        ("x", reg(id="y"), "differs from the entry point name"),
        ("x", reg(contract="2.0"), "registration format 2.0"),
        ("x", reg(capabilities={}), "at least one capability"),
        ("x", reg(capabilities={"teleport": {"contract": "1.0"}}), "unknown capability"),
        ("x", reg(capabilities={"completion_consumer": {"contract": "1.0"}}), "'deliver'"),
        ("x", reg(capabilities={"release_source": {"contract": "one"}}), "MAJOR.MINOR"),
        ("x", reg(config=[{"name": "lower", "type": "string"}]), "environment variable"),
        ("x", reg(config=[{"name": "A_B", "type": "float"}]), "type must be"),
        ("x", reg(config=[{"name": "A"}, {"name": "A"}]), "unique"),
        ("x", ["not", "a", "dict"], "must be a dict"),
    ],
)
def test_invalid_registrations(ext_id, registration, message):
    with pytest.raises(extensions.RegistrationError, match=message):
        extensions.parse_registration(ext_id, registration, None)


def test_incompatible_contract_and_config_problems(monkeypatch):
    monkeypatch.delenv("TEST_EXT_TOKEN", raising=False)
    monkeypatch.setenv("TEST_EXT_LIMIT", "lots")
    caps = {
        "release_source": {"contract": "2.0"},
        "completion_consumer": {"contract": "1.7", "deliver": "no_such_module_x:fn"},
    }
    ext = extensions.parse_registration("x", reg(capabilities=caps), "1.0.0")
    problems = " | ".join(extensions.check_extension(ext).problems)
    assert "release_source needs contract 2.0" in problems
    assert "completion_consumer needs contract 1.7" in problems
    assert "no_such_module_x:fn is not installed" in problems
    assert "required setting TEST_EXT_TOKEN is not set" in problems
    assert "TEST_EXT_LIMIT must be a whole number" in problems


def test_deprecated_contract_warns(monkeypatch):
    monkeypatch.setitem(
        # The newest 1.x serves a 1.0 consumer, so that is the version deprecated.
        extensions.DEPRECATED_CONTRACTS,
        "completion_consumer",
        {CONTRACTS["completion_consumer"][-1]: "dropped in 3.0"},
    )
    monkeypatch.setenv("TEST_EXT_TOKEN", "t")
    status = extensions.check_extension(extensions.parse_registration("x", reg(), None))
    assert status.ok and "deprecated: dropped in 3.0" in status.warnings[0]


def test_only_enabled_extensions_are_loaded(installed, monkeypatch):
    eps, enable = installed
    monkeypatch.setenv("TEST_EXT_TOKEN", "t")
    on, off = FakeEP("on-ext", reg()), FakeEP("off-ext", reg())
    eps += [on, off]
    enable("on-ext")
    consumers, problems = events.load_consumers()
    assert consumers == {"on-ext": fake_deliver} and problems == {}
    assert off.loads == 0
    assert events.enabled_names() == ["on-ext"]


def test_release_source_only_extension_is_not_a_consumer(installed):
    eps, enable = installed
    eps.append(FakeEP("src", reg(capabilities={"release_source": {"contract": "1.0"}}, config=[])))
    enable("src")
    assert events.load_consumers() == ({}, {}) and events.enabled_names() == []


def test_problem_extension_is_reported_not_loaded(installed, monkeypatch):
    eps, enable = installed
    monkeypatch.delenv("TEST_EXT_TOKEN", raising=False)
    eps += [FakeEP("needs-token", reg()), FakeEP("broken", RuntimeError("boom"))]
    enable("needs-token", "broken", "absent")
    consumers, problems = events.load_consumers()
    assert consumers == {}
    assert "TEST_EXT_TOKEN is not set" in problems["needs-token"]
    assert "invalid registration" in problems["broken"] and "boom" in problems["broken"]
    assert "not installed" in problems["absent"]


def test_duplicate_installs_are_a_problem(installed):
    eps, enable = installed
    eps += [FakeEP("dup", reg(), dist="one"), FakeEP("dup", reg(), dist="two")]
    enable("dup")
    (status,) = extensions.inspect()
    assert status.problems == ["installed more than once (one, two)"]


def test_check_command(installed, monkeypatch, capsys):
    eps, enable = installed
    eps.append(FakeEP("ext", reg()))
    enable("ext")
    monkeypatch.setenv("TEST_EXT_TOKEN", "s3cret-value")
    assert main(["check"]) == 0
    assert "1 enabled extension(s) compatible" in capsys.readouterr().out

    monkeypatch.setenv("TEST_EXT_LIMIT", "x")
    assert main(["check"]) == 1
    out = capsys.readouterr().out
    assert "cannot start" in out and "TEST_EXT_LIMIT must be a whole number" in out

    enable("ext", "gone")
    monkeypatch.delenv("TEST_EXT_LIMIT")
    assert main(["check"]) == 1
    assert "gone" in capsys.readouterr().out


def test_check_with_nothing_enabled(installed, capsys):
    assert main(["check"]) == 0
    assert "0 enabled extension(s)" in capsys.readouterr().out


def test_extensions_command_lists_installed_and_never_prints_secrets(
    installed, monkeypatch, capsys
):
    eps, enable = installed
    eps += [FakeEP("ext", reg()), FakeEP("other", reg(), version="9.9.9")]
    enable("ext")
    monkeypatch.setenv("TEST_EXT_TOKEN", "s3cret-value")
    assert main(["extensions"]) == 0
    out = capsys.readouterr().out
    assert "ext 1.2.3  enabled  ok" in out
    assert "other 9.9.9  disabled  ok" in out
    assert "setting TEST_EXT_TOKEN (string, required, secret): set" in out
    assert "setting TEST_EXT_LIMIT (int): not set" in out
    assert "s3cret-value" not in out
