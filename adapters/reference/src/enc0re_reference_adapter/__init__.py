"""Reference adapter: a release source and a completion consumer.

Source:   reads a synthetic tracker feed (JSON) and posts sightings through the
          HTTP release source contract 1.0 (docs/reference/contracts/release-source.md).
Consumer: polls the core for events (completion consumer contract 2.0) and
          appends them to a JSON Lines file
          (docs/reference/contracts/completion-event.md).

Each runs as its own process, configured by environment variables (README.md).
"""

CONTRACT = "1.0"
