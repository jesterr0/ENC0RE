# Upgrading Enc0re

1. Read the [CHANGELOG](https://github.com/jesterr0/ENC0RE/blob/main/CHANGELOG.md) from your version up to the new one.
2. Make a backup (see [Backups](backups.md)).
3. Fetch tags with `git fetch --tags` and check out the exact release tag as shown on GitHub. Set `ENC0RE_IMAGE` in `.env` to the corresponding versioned GHCR image.
4. Run `docker compose pull` to download the images ahead of the upgrade. For a source build, run `docker compose build`.
5. Run `docker compose config --quiet` and then `docker compose up -d --no-build --wait`. Migrations run on startup. Verify the new version with `docker compose exec web enc0re --version` (or at `/api/version`, signed in), then check web and worker logs.

If you deploy from a source archive, extract the new release to a temporary
directory first with its file permissions preserved. Copy the release files
into the existing installation, preserving `.env`, any local Compose
overrides and extension environment files. Compare the new `.env.example`
with your existing configuration and add any required settings. Keep the
Compose project name the same so the existing data volumes are reused.

**Moving to core 0.7 (one release across trackers).** No migration runs, but releases already recorded twice merge only when they are matched again, and a merge can't be undone except from the backup.

1. Make a backup, and try these steps on a restored copy first.
2. In **Settings → Variants**, check the dynamic range values. Dolby Vision and HDR10+ must have the keys `dv` and `hdr10plus` and carry HDR10. If your group makes `DV HDR10+` releases, there must be a value that carries both; add it before the next step.
3. In **Releases → Sources**, check for sources that are disabled or in review mode. Their recorded sightings would go to the review queue.
4. Run `docker compose exec worker enc0re reparse` and let the worker finish. Open Dolby Vision claims can complete here, which awards points and sends `claim.completed` to consumers such as announcers.

Merged releases lose their IDs, so tools that stored release IDs need to look them up again.

**Moving to core 0.4 (the Rust core).** From 0.4 the core is one Rust binary; the database stays, but the Python core's migration history is replaced, and nothing is loaded into the core any more.

1. Upgrade to the last Python release, 0.3.5, first (as above), so the database is at its final schema. Start it once and check it works.
2. Move every extension out of the image. A release source already talks to Enc0re over HTTP: run it as its own service ([Deploying extensions](../extensions/deploying.md)). A completion consumer must speak contract 2.0 (it asks Enc0re for its events): add it under **Releases → Deliveries**, give it the token, and run it as its own service. A derived image that installed extensions into Enc0re's image can't be built on 0.4.
3. Make a backup, then stop `web` and `worker` (`docker compose stop web worker`).
4. Switch `ENC0RE_IMAGE` to the 0.4 image, then take the database over once:

    ```sh
    docker compose run --rm --no-deps web adopt-database
    ```

    It checks that the database is at 0.3.5's schema, records the Rust core's baseline without running it, drops `alembic_version`, and applies later migrations. Any other database is refused and left as it was; `enc0re migrate` (and so `web` and `worker`) refuses a database the Python core created until it has been adopted.

5. Start as usual with `docker compose up -d --wait`. Remove `ENC0RE_EXTENSIONS` from `.env`: nothing reads it any more.

**Upgrading from the two-role version.** Existing accounts keep their roles. After starting the new version, promote the account that will administer the instance.

```sh
docker compose exec web enc0re promote-admin <name>
```

Sign in again as that account. The upgrade revokes pending Manager invites and password-reset links. An Admin can issue replacements. For recovery, the server operator can create a new Admin with `enc0re create-admin`.

Going back to an older version after its migrations ran is not supported; restore the backup instead.
