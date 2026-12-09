# Backups

A backup is three files:

- `database.dump`: the database without the catalog copy (the worker copies the catalog again). Themes, site CSS and personal CSS are stored here.
- `media.tar`: the media volume (logo, favicon, avatars, uploaded theme files).
- `version.txt`: the Enc0re version that made it.

### Make a backup

Run from the folder that holds `compose.yaml`, with the stack running:

```sh
umask 077   # the dump holds password hashes: only you may read it
B=backups/$(date +%F-%H%M) && mkdir -p "$B"
docker compose exec -T web enc0re --version > "$B/version.txt"
docker compose exec -T db pg_dump -U enc0re -d enc0re --format=custom --no-owner --no-privileges --exclude-table-data='catalog_(title|genre|title_genre|season|episode_group_part|movie_availability|season_availability)' > "$B/database.dump"
docker compose exec -T web tar -C /data/media -cf - . > "$B/media.tar"
```

Extensions keep their own files elsewhere (see [the extension deployment guide](../extensions/deploying.md)); back those up too. Dump the database first, then the media. A logo or avatar replaced between the two commands can go missing from the backup; run it when nobody is changing them. Keep copies on another machine. The commands fit in a nightly cron job.

### Restore a backup

The same steps restore into a new installation (another machine, or after `docker compose down -v`) and over the current one (for example after a failed upgrade).

1. On a new machine, follow steps 1 to 5 of [the installation guide](installation.md) but do not start the stack. Set `ENC0RE_IMAGE` to the version in `version.txt` or a newer one; a newer one migrates the restored database when it starts.
2. Stop the app and replace the database with an empty one:

   ```sh
   docker compose stop web worker
   docker compose up -d --wait db
   docker compose exec db dropdb -U enc0re --force --if-exists enc0re
   docker compose exec db createdb -U enc0re enc0re
   ```

3. Load the database and the media (this removes the media files that are there now):

   ```sh
   B=backups/2026-12-01-0300   # the backup to restore
   docker compose exec -T db pg_restore -U enc0re -d enc0re --no-owner --no-privileges --single-transaction --exit-on-error < "$B/database.dump"
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'find /data/media -mindepth 1 -delete && tar -C /data/media -xf -' < "$B/media.tar"
   ```

4. Start: `docker compose up -d`.
5. Copy the catalog: **Settings → Releases → Catalog → Copy now**, or `docker compose exec worker enc0re catalog-refresh`. Until it finishes, Browse and title pages are empty; claims, history and settings are already back.

Members stay logged in: their sessions are part of the backup.

### Without Docker

Use the same commands without the `docker compose exec` prefixes: `pg_dump --dbname=…` and `pg_restore --dbname=…` with `ENC0RE_DATABASE_URL` minus its `+psycopg`, and `tar -C "$ENC0RE_MEDIA_DIR"`. `pg_dump` must be the same major version as the database server or newer.
