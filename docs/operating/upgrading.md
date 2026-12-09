# Upgrading Enc0re

1. Read the [CHANGELOG](https://github.com/jesterr0/ENC0RE/blob/main/CHANGELOG.md) from your version up to the new one.
2. Make a backup (see [Backups](backups.md)).
3. Fetch tags with `git fetch --tags` and check out the exact release tag as shown on GitHub. Set `ENC0RE_IMAGE` in `.env` to the corresponding versioned GHCR image.
4. Run `docker compose pull` to download the images ahead of the upgrade. For a source build, run `docker compose build`. If you install extensions in a derived image, update its base image and build the derived image ([Deploying extensions](../extensions/deploying.md)).
5. Run `docker compose config --quiet` and then `docker compose up -d --no-build --wait`. Migrations run on startup. Verify the new version at `/api/version`, then check web and worker logs.

If you deploy from a source archive, extract the new release to a temporary
directory first with its file permissions preserved. Copy the release files
into the existing installation, preserving `.env`, any local Compose
overrides and extension environment files. Compare the new `.env.example`
with your existing configuration and add any required settings. Keep the
Compose project name the same so the existing data volumes are reused.

**Upgrading from the two-role version.** Existing accounts keep their roles. After starting the new version, promote the account that will administer the instance.

```sh
docker compose exec web enc0re promote-admin <name>
```

Sign in again as that account. The upgrade revokes pending Manager invites and password-reset links. An Admin can issue replacements. For recovery, the server operator can create a new Admin with `enc0re create-admin`.

Going back to an older version after its migrations ran is not supported; restore the backup instead.
