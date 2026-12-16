import tomllib
from pathlib import Path

import pytest
from packaging.version import Version

from enc0re import __version__
from enc0re.cli import main

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_version_comes_from_pyproject():
    # Python normalizes the version (0.1.0-dev.1 becomes 0.1.0.dev1); the tag
    # keeps pyproject's spelling (CI's image job compares them as strings).
    declared = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    assert Version(__version__) == Version(declared)


def test_version_endpoint_is_public(client):
    r = client.get("/api/version")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Enc0re",
        "version": __version__,
        "contracts": {
            "extension": ["1.0"],
            "release_source": ["1.0"],
            "completion_consumer": ["1.0", "1.1", "1.2"],
            "read_api": ["1.0", "1.1", "1.2"],
        },
        "events": {
            "claim.completed": [1],
            "claim.created": [1],
            "claim.canceled": [1],
            "claim.expired": [1],
            "claim.renewed": [1],
            "tool.released": [1],
            "forum.topic_published": [1],
            "request.opened": [1],
            "ops.error": [1],
            "ops.claim_review": [1],
            "ops.points_report": [1],
            "ops.review_summary": [1],
        },
    }


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert capsys.readouterr().out.strip() == f"enc0re {__version__}"


@pytest.mark.parametrize("modified", ["0", "1"])
def test_version_endpoint_reports_source_build(client, monkeypatch, modified):
    revision = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setenv("ENC0RE_BUILD_REVISION", revision)
    monkeypatch.setenv("ENC0RE_BUILD_MODIFIED", modified)

    response = client.get("/api/version")
    assert response.status_code == 200
    assert response.json()["revision"] == revision
    assert response.json()["modified"] is (modified == "1")
