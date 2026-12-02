import tomllib
from pathlib import Path

import pytest

from enc0re import __version__
from enc0re.cli import main

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_version_comes_from_pyproject():
    assert __version__ == tomllib.loads(PYPROJECT.read_text())["project"]["version"]


def test_version_endpoint_is_public(client):
    r = client.get("/api/version")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Enc0re",
        "version": __version__,
        "contracts": {
            "extension": ["1.0"],
            "release_source": ["1.0"],
            "completion_consumer": ["1.0"],
        },
        "events": {"claim.completed": [1]},
    }


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert capsys.readouterr().out.strip() == f"enc0re {__version__}"
