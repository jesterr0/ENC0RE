"""Reference adapter: a release source and a completion consumer.

Source:   reads a synthetic tracker feed (JSON) and posts sightings through the
          HTTP release source contract 1.0 (docs/contracts/release-source.md).
Consumer: appends completion events to a JSON Lines file
          (docs/contracts/completion-event.md).
"""

CONTRACT = "1.0"
