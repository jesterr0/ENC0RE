# Deploy your extension

How an extension gets into a running Enc0re installation. Both kinds only need to reach Enc0re over HTTP, so each runs as its own process: a **release source** reports releases, a **completion consumer** asks for its events.

## A completion consumer

Run the consumer as a service of its own, in the same Compose project, so it reaches Enc0re at `http://web:8417`:

```yaml
  my-tracker-consumer:
    image: my-tracker:1.2.0                # the consumer's own image
    command: ["my-tracker-consumer"]       # it loops: ask, act, acknowledge, wait
    environment:
      ENC0RE_URL: http://web:8417
    env_file: my-tracker-consumer.env      # ENC0RE_CONSUMER_TOKEN and tracker credentials
    volumes:
      - my_tracker_state:/state            # what it has already delivered
    depends_on:
      web: {condition: service_healthy}
    restart: unless-stopped

volumes:
  my_tracker_state:
```

The token comes from **Releases → Deliveries** (`ENC0RE_CONSUMER_TOKEN=cc_…`). Keep it and the tracker's credentials in a file of their own (mode 600, out of version control), read only by the consumer, not in Enc0re's `.env`. Keep the consumer's state on a volume, as above, so it survives a rebuild: a consumer that remembers delivered event IDs in a file would otherwise forget them and post again. Back that volume up along with Enc0re ([Backups](../operating/backups.md)).

While the consumer is stopped, its events wait in Enc0re; it catches up when it starts again. **Releases → Deliveries** shows when it last asked for events and its last error.

## A release source

A release source only needs to reach Enc0re's web address; it doesn't have to be installed in the image. Run it the way you schedule anything: a systemd timer or cron job, a container of its own, or a service in the same Compose project that reaches `http://web:8417`:

```yaml
  my-tracker-source:
    image: my-tracker:1.2.0               # the extension's own image
    entrypoint: ["sh", "-c", "while true; do my-tracker-source; sleep 600; done"]
    environment:
      MY_TRACKER_CORE_URL: http://web:8417
    env_file: my-tracker.env              # its token and tracker credentials (below)
    depends_on:
      web: {condition: service_healthy}   # web answers once its migrations ran
    restart: unless-stopped
```

The token comes from **Releases → Sources** (`MY_TRACKER_SOURCE_TOKEN=cs_…`). `compose.yaml` hands the whole of `.env` to `web` and `worker`, so tracker credentials kept there reach Enc0re's own containers too. Keep a source's token and tracker credentials in a file of their own instead (mode 600, out of version control), read only by the source: `env_file: my-tracker.env` on its service. A pass that fails (Enc0re restarting, a network error) exits non-zero; the loop tries again at its next round.

## Pinning versions

Pin the extension's version as you pin Enc0re's. The contract versions are what tie the two together: `GET /api/version` lists the ones a running core supports, and a consumer's `GET /api/consumer/v2/consumer` answers with them too.
