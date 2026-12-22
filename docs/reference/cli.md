# Command line reference

`enc0re` is the core's command line entry point. In a Compose installation, run it inside the web container: `docker compose exec web enc0re <command>`.

## Starting the services

| Command | What it does |
| --- | --- |
| `enc0re web [--host H] [--port P]` | Apply migrations, run the web server (default `0.0.0.0:8417`). |
| `enc0re worker` | Apply migrations, run the background worker (matching, claim expiry and reminders, event delivery, catalog refresh). |
| `--no-migrate` | Flag on both: start without applying migrations, for operators who run them separately. Migrations are serialized by an advisory lock, so `web` and `worker` can start together. |

## Database and health

| Command | What it does |
| --- | --- |
| `enc0re migrate` | Apply database migrations, then seed branding from the environment if set. Also what `web` and `worker` run on startup. Refuses a database the Python core created: see `adopt-database`. |
| `enc0re adopt-database` | Take over the database of an install that ran the Python core (0.3.x): it must be at the last Python release's schema. Run once when moving to core 0.4 ([upgrading](../operating/upgrading.md)). |
| `enc0re health [--port P]` | Exit 0 when the web server on this machine answers `GET /api/health` (default port 8417). The Compose file's health check for `web`. |
| `enc0re --version` | Print the core version. `GET /api/version` on a running core reports the same to signed-in members, plus the contract versions it supports, which anyone can read. |

## Accounts

| Command | What it does |
| --- | --- |
| `enc0re create-admin NAME` | Create an Admin account. Reads the exported `ENC0RE_NEW_PASSWORD` or prompts once for the password. |
| `enc0re create-manager NAME` | Create a Manager — or, on an empty database, the first Admin. Same password handling. |
| `enc0re promote-admin NAME` | Promote an existing active account to Admin. |
| `enc0re disable-user NAME` | Deactivate an account and revoke its access (sessions and API tokens). Refuses to deactivate the group's last active Admin. |
| `enc0re enable-user NAME` | Reactivate an account. |
| `enc0re reset-password NAME` | Set a new password for an active account (prompts twice); ends that account's sessions. |
| `enc0re reset-two-factor NAME` | Turn off a member's two-factor login and sign them out everywhere — for recovering an account when no Admin can reset it from the UI. |

## Moving from another site

Both read a CSV file, or `-` for standard input (`docker compose exec -T web enc0re import-members - < members.csv`). The whole file is checked first: any bad row and nothing is written, with each problem listed by line. Rows already imported are skipped, so a file can be run again. `--dry-run` checks the file and reports what it would do without changing anything.

| Command | What it does |
| --- | --- |
| `enc0re import-members FILE` | Create accounts. Columns: `username` (required), `email` (contact email), `role` (`member` or `manager`, default `member`), `joined_at` (keeps their join date, so they aren't "new" for contribution). Imported accounts get a password nobody knows: an Admin sends each one a password reset link from **Members**. Existing usernames are skipped. |
| `enc0re import-contribution FILE` | Add contribution entries with their original dates. Columns: `member`, `points` (non-zero, up to ±100,000), `earned_at`, `reason`. Each row is an adjustment earned at `earned_at`: within the window it counts as active and falls off on time; older, it counts toward all-time points only. Prints each member's resulting active and all-time points. |

`earned_at` and `joined_at` are ISO dates (`2024-03-01`, midnight UTC) or date and time (`2024-03-01T18:30:00`, UTC unless it has an offset).

## Maintenance

| Command | What it does |
| --- | --- |
| `enc0re catalog-refresh` | Refresh the catalog projection (titles, seasons, availability) from the TMDB-Service database now, instead of waiting for the worker. Prints the refresh stats, or that another refresh is already running. |
| `enc0re reparse` | Match stored sightings again after a parser fix: re-queues unresolved, ignored and matched sightings for the worker. |
| `enc0re reparse --unresolved` | Re-queue only the sightings in review. |

## Where things live

- Environment variables and instance settings: [configuration](../operating/configuration.md).
- Extensions: [the extension guides](../extensions/index.md); versions: [compatibility and deprecation](contracts/extensions.md).
- Backups before any of the above: [backups](../operating/backups.md).
