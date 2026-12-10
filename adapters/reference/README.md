# Reference adapter

A release source and a completion consumer, built only against the public contracts:

- `docs/reference/contracts/release-source.md` (release source 1.0)
- `docs/reference/contracts/completion-event.md` (completion consumer 1.0)

It uses the Python standard library only and imports nothing from the core. Use it as a starting point for a real tracker adapter.

## Release source

1. In the app, open **Releases → Sources**, add a source, and copy its token.
2. Install and run:

   ```sh
   uv tool install ./adapters/reference      # or: pip install ./adapters/reference
   ENC0RE_URL=http://localhost:8080 ENC0RE_SOURCE_TOKEN=cs_... \
     enc0re-reference-adapter adapters/reference/examples/feed.json
   ```

It maps each tracker item onto a sighting, posts batches (`--batch-size`, default 100), and sends the last item id as the checkpoint. A second run resumes after the checkpoint. `--replay` sends everything again; the core ignores unchanged items.

| Environment variable | Default | Used by |
| --- | --- | --- |
| `ENC0RE_URL` | `http://localhost:8080` | Source CLI. Override it with `--url`. |
| `ENC0RE_SOURCE_TOKEN` | Required | Source CLI. Use the token for the registered release source. |
| `ENC0RE_REFERENCE_EVENTS_FILE` | Required for the enabled extension | Completion consumer. Use a writable file path in the worker's environment and persist its parent directory across worker replacements. |

## Completion consumer

Install the package into the core's environment, then enable the extension by its ID and set its file:

```sh
ENC0RE_EXTENSIONS=reference
ENC0RE_REFERENCE_EVENTS_FILE=/data/ext/completions.jsonl
```

`enc0re extensions` shows it with its capabilities and settings; `enc0re check` fails if it is enabled but missing, incompatible, or `ENC0RE_REFERENCE_EVENTS_FILE` is unset. The registration is the `EXTENSION` dict in `src/enc0re_reference_adapter/__init__.py`, exposed through the `enc0re.extensions` entry point in `pyproject.toml` (format: `docs/reference/contracts/extensions.md`).

The worker calls `enc0re_reference_adapter.consumer:deliver` for every completion. The consumer skips event ids it already wrote, because delivery is at least once.

## Tests

`tests/test_contract.py` runs the adapter test kit (`adapters/testkit`) against both halves. It is the worked example for your own adapter. From the repository root:

```sh
uv run --no-project --python 3.13 --with ./adapters/reference --with ./adapters/testkit   pytest adapters/reference/tests
```

## Versions

The adapter is versioned on its own (`version` in `pyproject.toml`), separately from the core. What ties the two together is the contract version: this adapter speaks release source 1.0 and completion consumer 1.0, and `GET /api/version` on a running core lists the versions it supports.
