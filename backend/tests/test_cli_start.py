"""`enc0re web` and `enc0re worker` check extensions and migrate before starting."""

import pytest

from enc0re import cli


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "cmd_check", lambda _a: seen.append("check") or 0)
    monkeypatch.setattr(cli, "cmd_migrate", lambda _a: seen.append("migrate") or 0)
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: seen.append("serve"))
    monkeypatch.setattr("enc0re.worker.main.run_forever", lambda: seen.append("work"))
    return seen


@pytest.mark.parametrize(("command", "last"), [("web", "serve"), ("worker", "work")])
def test_start_checks_then_migrates(calls, command, last):
    assert cli.main([command]) == 0
    assert calls == ["check", "migrate", last]


@pytest.mark.parametrize(("command", "last"), [("web", "serve"), ("worker", "work")])
def test_no_migrate_skips_both(calls, command, last):
    assert cli.main([command, "--no-migrate"]) == 0
    assert calls == [last]


def test_failed_check_stops_before_migrating(calls, monkeypatch):
    monkeypatch.setattr(cli, "cmd_check", lambda _a: calls.append("check") or 1)
    assert cli.main(["web"]) == 1
    assert calls == ["check"]


def test_start_migrates_a_real_database(monkeypatch):
    """Without mocks for check and migrate: the test database is already at head."""
    served = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: served.append(k["access_log"]))
    monkeypatch.delenv("ENC0RE_EXTENSIONS", raising=False)
    assert cli.main(["web"]) == 0
    assert served == [False]
