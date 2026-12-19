# Reference adapter

A release source and a completion consumer, built only against the public contracts:

- `docs/reference/contracts/release-source.md` (release source 1.0)
- `docs/reference/contracts/completion-event.md` (completion consumer 2.0)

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
| `ENC0RE_URL` | `http://localhost:8080` | Both CLIs. Override it with `--url`. |
| `ENC0RE_SOURCE_TOKEN` | Required | Source CLI. Use the token for the registered release source. |
| `ENC0RE_CONSUMER_TOKEN` | Required | Consumer CLI. Use the token for the registered consumer. |
| `ENC0RE_REFERENCE_EVENTS_FILE` | Required | Consumer CLI. The JSON Lines file it appends events to; keep it on a volume that survives the consumer's container. |

## Completion consumer

1. In the app, open **Releases → Deliveries**, add a consumer with the event types it should receive, and copy its token.
2. Install and run:

   ```sh
   uv tool install ./adapters/reference
   ENC0RE_URL=http://localhost:8080 ENC0RE_CONSUMER_TOKEN=cc_... \
   ENC0RE_REFERENCE_EVENTS_FILE=./completions.jsonl enc0re-reference-consumer
   ```

It asks the core for its events every 30 seconds (`--interval`; `--once` runs one pass and exits), appends each to the file and acknowledges it. It skips event ids it already wrote, because delivery is at least once, and acknowledges an event it cannot write as failed, with the reason, so the core offers it again later. It stops when the core refuses its token or the consumer is paused.

`enc0re_reference_adapter.consumer:deliver` is the handler on its own. The `EXTENSION` registration still declares it for the Python core, which called it in process (contract 1.x).

## Tests

`tests/test_contract.py` runs the adapter test kit (`adapters/testkit`) against both halves, and `parity/tests/test_consumers.py` runs the consumer against the Rust core. It is the worked example for your own adapter. From the repository root:

```sh
uv run --no-project --python 3.13 --with ./adapters/reference --with ./adapters/testkit   pytest adapters/reference/tests
```

## Versions

The adapter is versioned on its own (`version` in `pyproject.toml`), separately from the core. What ties the two together is the contract version: this adapter speaks release source 1.0 and completion consumer 2.0, and `GET /api/version` on a running core lists the versions it supports.
