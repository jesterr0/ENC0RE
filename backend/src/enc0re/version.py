"""The core's version and the contract versions it supports.

One version for the core (SemVer), read from the installed distribution, so
`backend/pyproject.toml` is the only place it is written. Extensions check the
contract versions, not the core version (docs/contracts/).
"""

import os

from enc0re import __version__
from enc0re.event_types import EVENT_TYPES
from enc0re.ingest import SUPPORTED_CONTRACTS

# Contract name -> supported versions, oldest first.
CONTRACTS: dict[str, list[str]] = {
    "extension": ["1.0"],  # the registration format (enc0re.extensions)
    "release_source": list(SUPPORTED_CONTRACTS),
    "completion_consumer": ["1.0", "1.1", "1.2", "1.3", "1.4", "1.5", "1.6"],
    "read_api": [
        "1.0",
        "1.1",
        "1.2",
        "1.3",
        "1.4",
        "1.5",
        "1.6",
        "1.7",
        "1.8",
    ],  # /api/v1, personal API tokens (docs/contracts/read-api.md)
}

# Contract name -> {version: note}: still supported, to be dropped in a later
# major release (policy in docs/contracts/extensions.md). `enc0re check` warns.
DEPRECATED_CONTRACTS: dict[str, dict[str, str]] = {}

# Event type -> payload versions the core emits.
EVENTS: dict[str, list[int]] = {t: [v] for t, (v, _) in EVENT_TYPES.items()}


def version_info() -> dict:
    info = {"name": "Enc0re", "version": __version__, "contracts": CONTRACTS, "events": EVENTS}
    if revision := os.environ.get("ENC0RE_BUILD_REVISION"):
        info["revision"] = revision
        info["modified"] = os.environ.get("ENC0RE_BUILD_MODIFIED") == "1"
    return info
