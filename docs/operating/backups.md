# Backups

A backup is three files:

- `database.dump`: the database without the catalog copy (the worker copies the catalog again). Themes, site CSS and personal CSS are stored here.
- `media.tar`: the media volume (logo, favicon, avatars, uploaded theme files, the Tools page's files).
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

4. Invalidate restored credentials before starting the app. A backup can contain sessions, API tokens, source tokens, and links that were revoked after it was taken. This stops existing sessions and requires issuing new tokens and links. The cleanup also disables all release sources and clears pending two-factor enrollment.

   ```sh
   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U enc0re -d enc0re <<'SQL'
   BEGIN;
   DELETE FROM user_session;
   DELETE FROM login_challenge;
   DELETE FROM api_token;
   UPDATE access_link SET revoked_at = now()
   WHERE used_at IS NULL AND revoked_at IS NULL;
   UPDATE app_user SET totp_pending_secret = NULL WHERE totp_pending_secret IS NOT NULL;
   UPDATE release_source
   SET enabled = false, token_hash = encode(sha256(gen_random_uuid()::text::bytea), 'hex');
   COMMIT;
   SQL
   ```

5. Reconcile membership and administrator access against your current records before allowing traffic. A restore can also bring back a deactivated account, an old password, or a previously removed second factor. For affected accounts, keep access restricted until you have reapplied the post-backup recovery or role changes.
6. Start the app with `docker compose up -d`. Rotate each source token in **Releases → Sources**, update its adapter, and enable the source when ready.
7. Copy the catalog in **Settings → Releases → Catalog → Copy now**, or run `docker compose exec worker enc0re catalog-refresh`. Browse and title pages populate when the catalog copy finishes.

### Without Docker

Use the same commands without the `docker compose exec` prefixes: `pg_dump --dbname=…` and `pg_restore --dbname=…` with `ENC0RE_DATABASE_URL` (minus `+psycopg`, if it has the older SQLAlchemy form), and `tar -C "$ENC0RE_MEDIA_DIR"`. Run the credential cleanup with `psql --dbname=…` while the app is stopped. `pg_dump` must be the same major version as the database server or newer.
