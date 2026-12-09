"""Reference adapter: a release source and a completion consumer.

Source:   reads a synthetic tracker feed (JSON) and posts sightings through the
          HTTP release source contract 1.0 (docs/reference/contracts/release-source.md).
Consumer: appends completion events to a JSON Lines file
          (docs/reference/contracts/completion-event.md).
"""

CONTRACT = "1.0"

# Registration, read by the core through the entry point in pyproject.toml
# (group "enc0re.extensions"; docs/reference/contracts/extensions.md). A plain dict, so
# declaring the extension imports nothing from the core.
EXTENSION = {
    "contract": "1.0",
    "id": "reference",
    "name": "Reference adapter (synthetic feed, JSON Lines consumer)",
    "capabilities": {
        # Runs as its own process and talks to the core over HTTP.
        "release_source": {"contract": CONTRACT},
        "completion_consumer": {
            "contract": "1.0",
            "deliver": "enc0re_reference_adapter.consumer:deliver",
        },
    },
    "config": [
        {
            "name": "ENC0RE_REFERENCE_EVENTS_FILE",
            "type": "path",
            "required": True,
            "description": "JSON Lines file the consumer appends completion events to.",
        },
        {
            "name": "ENC0RE_SOURCE_TOKEN",
            "type": "string",
            "secret": True,
            "description": "The source's token; read by the release source process only.",
        },
        {
            "name": "ENC0RE_URL",
            "type": "url",
            "description": "The core's address for the release source process.",
        },
    ],
}
