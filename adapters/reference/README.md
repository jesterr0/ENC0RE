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
   CLAIMS_URL=http://localhost:8080 CLAIMS_SOURCE_TOKEN=cs_... \
     claims-reference-adapter adapters/reference/examples/feed.json
   ```

It maps each tracker item onto a sighting, posts batches (`--batch-size`, default 100), and sends the last item id as the checkpoint. A second run resumes after the checkpoint. `--replay` sends everything again; the core ignores unchanged items.

## Completion consumer

Install the package into the core's environment, then set:

```sh
CLAIMS_CONSUMERS=reference-jsonl
CLAIMS_REFERENCE_EVENTS_FILE=/data/completions.jsonl
```

The worker calls `claims_reference_adapter.consumer:deliver` for every completion. The consumer skips event ids it already wrote, because delivery is at least once.
