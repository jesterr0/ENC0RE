"""The core's version and the contract versions it supports.

One version for the core (SemVer), read from the installed distribution, so
`backend/pyproject.toml` is the only place it is written. Extensions check the
contract versions, not the core version (docs/contracts/).
"""

from enc0re import __version__
from enc0re.ingest import SUPPORTED_CONTRACTS
from enc0re.matching.complete import EVENT_TYPE, EVENT_VERSION

# Contract name -> supported versions, oldest first.
CONTRACTS: dict[str, list[str]] = {
    "extension": ["1.0"],  # the registration format (enc0re.extensions)
    "release_source": list(SUPPORTED_CONTRACTS),
    "completion_consumer": ["1.0"],
}

# Contract name -> {version: note}: still supported, to be dropped in a later
# major release (policy in docs/contracts/extensions.md). `enc0re check` warns.
DEPRECATED_CONTRACTS: dict[str, dict[str, str]] = {}

# Event type -> payload versions the core emits.
EVENTS: dict[str, list[int]] = {EVENT_TYPE: [EVENT_VERSION]}


def version_info() -> dict:
    return {"name": "Enc0re", "version": __version__, "contracts": CONTRACTS, "events": EVENTS}
