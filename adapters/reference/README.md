# Reference adapter

A release source and a completion consumer, built only against the public contracts:

- `docs/contracts/release-source.md` (release source 1.0)
- `docs/contracts/completion-event.md` (completion consumer 1.0)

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

## Completion consumer

Install the package into the core's environment, then set:

```sh
ENC0RE_CONSUMERS=reference-jsonl
ENC0RE_REFERENCE_EVENTS_FILE=/data/completions.jsonl
```

The worker calls `enc0re_reference_adapter.consumer:deliver` for every completion. The consumer skips event ids it already wrote, because delivery is at least once.

## Versions

The adapter is versioned on its own (`version` in `pyproject.toml`), separately from the core. What ties the two together is the contract version: this adapter speaks release source 1.0 and completion consumer 1.0, and `GET /api/version` on a running core lists the versions it supports.
