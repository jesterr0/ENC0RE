# Command line reference

`enc0re` is the core's command line entry point. In a Compose installation, run it inside the web container: `docker compose exec web enc0re <command>`.

## Starting the services

| Command | What it does |
| --- | --- |
| `enc0re web [--host H] [--port P]` | Check extensions, apply migrations, run the web server (default `0.0.0.0:8080`). |
| `enc0re worker` | Check extensions, apply migrations, run the background worker (matching, claim expiry and reminders, event delivery, catalog refresh). |
| `--no-migrate` | Flag on both: start without checking extensions or applying migrations, for operators who run those separately. Migrations are serialized by an advisory lock, so `web` and `worker` can start together. |

## Extensions and health

| Command | What it does |
| --- | --- |
| `enc0re check` | Refuse to start when an enabled extension is missing, incompatible or lacks a required setting. Prints the supported contract versions. Exits non-zero on problems. |
| `enc0re extensions` | List every installed extension (enabled or not) with its version, capabilities and settings — secret settings show set/not set, never the value. |
| `enc0re migrate` | Apply database migrations, then seed branding from the environment if set. Also what `web` and `worker` run on startup. |
| `enc0re --version` | Print the core version. `GET /api/version` on a running core reports the same, plus the contract versions it supports. |

## Accounts

| Command | What it does |
| --- | --- |
| `enc0re create-admin NAME` | Create an Admin account. Prompts for the password twice (or reads `ENC0RE_NEW_PASSWORD`). |
| `enc0re create-manager NAME` | Create a Manager — or, on an empty database, the first Admin. Same password handling. |
| `enc0re promote-admin NAME` | Promote an existing active account to Admin. |
| `enc0re disable-user NAME` | Deactivate an account and revoke its access (sessions and API tokens). Refuses to deactivate the group's last active Admin. |
| `enc0re enable-user NAME` | Reactivate an account. |
| `enc0re reset-password NAME` | Set a new password for an active account (prompts twice); ends that account's sessions. |
| `enc0re reset-two-factor NAME` | Turn off a member's two-factor login and sign them out everywhere — for recovering an account when no Admin can reset it from the UI. |

## Maintenance

| Command | What it does |
| --- | --- |
| `enc0re catalog-refresh` | Refresh the catalog projection (titles, seasons, availability) from the TMDB-Service database now, instead of waiting for the worker. Prints the refresh stats, or that another refresh is already running. |
| `enc0re reparse` | Match stored sightings again after a parser fix: re-queues unresolved, ignored and matched sightings for the worker. |
| `enc0re reparse --unresolved` | Re-queue only the sightings in review. |

## Where things live

- Environment variables and instance settings: [configuration](../operating/configuration.md).
- Extensions: [the extension guides](../extensions/index.md); the registration format: [registration contract](contracts/extensions.md).
- Backups before any of the above: [backups](../operating/backups.md).