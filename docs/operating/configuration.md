# Configuration reference

Enc0re has three kinds of settings:

1. **Environment variables** configure the processes: database connections, cookies, which extensions to load. Put them in `.env` next to `compose.yaml`. Run `docker compose up -d` to apply changes and recreate affected containers. A plain `docker compose restart` uses the configuration already in those containers.
2. **Instance settings** are the group's rules and look. They live in Enc0re's database and Admins change them under **Settings**. They take effect at once.
3. **Extension settings** are environment variables that each extension declares for itself. They are not listed here: run `enc0re extensions` (`docker compose exec web enc0re extensions`) to see each installed extension's settings, which are required, and whether they are set. Secret values are never printed.

`backend/tests/test_configuration_doc.py` fails when a variable or setting is missing from this page or its default here is wrong.

## Environment variables

Booleans accept `true`/`false`, `1`/`0`, `yes`/`no`, `on`/`off`.
Compose uses the installation's `.env` for interpolation and passes that
file to both `web` and `worker`. Its service-level `environment` entries
take precedence over the file, including the generated
`ENC0RE_DATABASE_URL`. If you set a Compose interpolation variable in your
shell, that value takes precedence over the corresponding value in `.env`.

Outside Compose, Core settings and first-run branding seeds are read from
the process environment and from `.env` in the current working directory.
Exported variables take precedence. Command-specific variables, build
metadata and extension settings are read directly from the process
environment. Export those before starting the command or use the service's
environment configuration.

### Core

Read by `web`, `worker` and the `enc0re` command.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/enc0re` | Enc0re's own PostgreSQL database. The SQLAlchemy form (`postgresql+psycopg://`) is accepted too. Compose sets it from `ENC0RE_DB_PASSWORD`; don't set it in `.env` there. |
| `ENC0RE_CATALOG_DATABASE_URL` | (empty) | Read-only PostgreSQL URL for TMDB-Service, used by the worker and `enc0re catalog-refresh`. The web process reads Enc0re's local copy. An empty URL disables catalog copies. |
| `ENC0RE_SETUP_TOKEN` | (empty) | Operator secret required for browser setup of the first Admin. Empty disables browser setup. |
| `ENC0RE_SECURE_COOKIES` | `true` | Mark the session cookie `Secure`, so browsers send it over HTTPS only. Set `false` only to test over plain HTTP; logins don't work over HTTP while it is `true`. |
| `ENC0RE_SESSION_DAYS` | `30` | Days a login lasts. Set a whole number of at least 1. |
| `ENC0RE_SESSION_COOKIE_NAME` | `enc0re_session` | Name of the session cookie. Change it if two installations share a host name (different ports, same name: browsers would mix their cookies). |
| `ENC0RE_EXTENSIONS` | (empty) | Comma-separated IDs of the extensions to load ([the registration contract](../reference/contracts/extensions.md)). Installed but unlisted extensions are never loaded. `enc0re check` refuses to start when a listed one is missing, incompatible or lacks a required setting. |
| `ENC0RE_WORKER_POLL_SECONDS` | `15` | Seconds the worker waits between rounds of matching, deliveries, expiry and scheduled catalog copies. Accepts positive fractional values. |
| `ENC0RE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. What goes to the container's output. |
| `ENC0RE_LOG_DB_LEVEL` | `WARNING` | The lowest level that is also stored for the [log viewer](../using/managers/logs.md): `INFO`, `WARNING` or `ERROR`. |
| `ENC0RE_MEDIA_DIR` | `backend/media` in a checkout; `/data/media` in the image | Uploaded files: logos, favicons, avatars, theme and CSS files. A persistent volume (`enc0re_media`) in Compose. |
| `ENC0RE_FRONTEND_DIR` | `frontend/build` in a checkout; `/app/frontend` in the image | The built web UI that `web` serves. Empty: serve the API only. |
| `ENC0RE_DOCS_PATH` | (empty) | Serve this user guide at this path, such as `/docs`, and link it from the account menu. Empty: not served. It must start with `/` and can't be under `/api`, `/media` or `/_app`; pick one no page of the app uses ([serving the guide](installation.md#serving-the-user-guide)). |
| `ENC0RE_DOCS_DIR` | `site` in a checkout; `/app/docs` in the image | The built guide (`zensical build`). The image includes it. Point it at another static build, such as your group's own guide, to serve that instead ([serving the guide](installation.md#serving-the-user-guide)). |
| `ENC0RE_DOCS_ACCESS` | `public` | Who can read the guide: `public` (anyone who can reach the site) or `members` (signed-in members only; anyone else is sent to sign in and brought back to the page). |

### Read by one command

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_FORWARDED_ALLOW_IPS` | `127.0.0.1` | Addresses or CIDR ranges of reverse proxies that `enc0re web` trusts for `X-Forwarded-For` and `X-Forwarded-Proto`. Use a comma-separated list or `*` to trust any sender. These headers affect the client address used for login throttling and the scheme of redirects. See [HTTPS setup](installation.md#5-https-with-a-reverse-proxy). |
| `ENC0RE_NEW_PASSWORD` | (empty) | `enc0re create-admin NAME` and `enc0re create-manager NAME`: the password, for scripts. Without it the command prompts. |

### Build metadata

Pass these as Docker build arguments to include them in the image's
environment. The version endpoint and site footer use them to identify the
running build.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_BUILD_REVISION` | (empty) | Git revision of the source used to build the image. Empty omits revision metadata. |
| `ENC0RE_BUILD_MODIFIED` | `0` | Set to `1` when the build includes uncommitted source changes. Used when a revision is set. |

The Dockerfile configures uv to compile bytecode (`UV_COMPILE_BYTECODE=1`)
and copy installed dependencies (`UV_LINK_MODE=copy`). Its project
environment is `UV_PROJECT_ENVIRONMENT=/opt/venv`, with
`/opt/venv/bin` first on `PATH`. It uses the image's Python
(`UV_PYTHON=/usr/local/bin/python3`, `UV_PYTHON_DOWNLOADS=never`).

### First-run branding

Each seed is applied by `enc0re migrate` when its setting has no stored
value. Startup runs that same step by default for both `web` and `worker`.
The seed itself stores the setting. Make later changes under **Settings →
Appearance**. If you seed images in Compose, mount the files at the same
paths in both services so either process can apply the seeds on startup.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_BRANDING_SITE_NAME` | (empty) | Site name. |
| `ENC0RE_BRANDING_PALETTE` | (empty) | JSON palette, e.g. `{"light": {"accent": "#3346c7"}, "dark": {"accent": "#9aa8ff"}}`. Tokens: [theming](theming.md). |
| `ENC0RE_BRANDING_LOGO_FILE` | (empty) | Path of a logo image inside the container (PNG, JPEG, WebP, GIF, ICO or SVG; at most 512 KB). Mount it as a volume. |
| `ENC0RE_BRANDING_FAVICON_FILE` | (empty) | Path of a favicon inside the container (same types; at most 128 KB). |

### Compose only

Read by `compose.yaml` and `deploy/compose.shared-catalog.yaml`, not by Enc0re itself.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_DB_PASSWORD` | (required) | Password of the bundled `db` service's `enc0re` user. Set it before the first start; changing it later needs `ALTER USER` in the database too. |
| `ENC0RE_PORT` | `127.0.0.1:8080` | Host address and port for the web UI. The default binds only to loopback for a host proxy. For a container proxy, use the [proxy network override](installation.md#5-https-with-a-reverse-proxy) to remove the host port mapping. |
| `ENC0RE_IMAGE` | `enc0re:local` | Image for `web` and `worker`. Set `ghcr.io/jesterr0/enc0re:X.Y.Z` to run a published release instead of building. |
| `ENC0RE_CATALOG_NETWORK` | (required with the shared-catalog file) | The existing Docker network of a TMDB-Service stack the worker joins. |
| `COMPOSE_FILE` | `compose.yaml` | Compose's own variable. `compose.yaml:deploy/compose.shared-catalog.yaml` turns on the shared TMDB-Service setup. |
| `COMPOSE_PROJECT_NAME` | (installation directory name) | Compose project identity. Keep it stable so deployments reuse their named volumes. |
| `COMPOSE_PROFILES` | (empty) | Compose's own variable. `bundled-catalog` runs TMDB-Service with this installation, so plain `docker compose up -d` includes it. |

Bundled TMDB-Service only (`--profile bundled-catalog`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `TMDB_READ_ACCESS_TOKEN` | (empty) | TMDB API read access token for TMDB-Service. Required for its imports. |
| `TMDB_DB_PASSWORD` | (empty) | Password of TMDB-Service's own database user. |
| `ENC0RE_READER_PASSWORD` | (empty) | Password for the read-only `enc0re_reader` role, created on the TMDB database's first start by `deploy/tmdb-readonly-role.sh`. Use the same password in `ENC0RE_CATALOG_DATABASE_URL`. |
| `TMDB_SERVICE_VERSION` | `1.5.0` | TMDB-Service image tag. 1.5.0 or later stores TMDB's episode groups; with 1.4.0 the catalog copy works but has none. |

The bundled database images receive `POSTGRES_USER`, `POSTGRES_PASSWORD`
and `POSTGRES_DB` from Compose. The catalog role script uses
`POSTGRES_USER` and `POSTGRES_DB` from the TMDB database container when run
manually. Compose also supplies `DATABASE_URI` and `API_ENABLED=false` to
the bundled TMDB-Service worker. Set the corresponding Compose inputs above
when using the supplied stack.

### Development only

| Variable | Default | Meaning |
| --- | --- | --- |
| `ENC0RE_TEST_ADMIN_URL` | `postgresql://postgres:postgres@localhost:5432/postgres` | Export a libpq URL to a disposable PostgreSQL server with a superuser login. The backend tests replace `enc0re_test` and `enc0re_test_catalog`. The upgrade check replaces `enc0re_upgrade` and `enc0re_upgrade_catalog` and removes them on exit unless run with `--keep`. |

## Instance settings

Admins change these in the app under **Settings**. The configuration tabs are **Group** (Group, Sign-in, Navigation), **Variants** (Release variants, Claims needing review), **Releases** (Release matching, Catalog), **Modules** (Contribution, Tools, Forum, Requests), **Moderation** (Member labels, Blocked titles) and **Appearance** (Branding, Themes and CSS). "Settings → X" below names a card on one of them. A setting that was never saved uses its default, so a later release that changes a default changes it for installations that never touched it (the CHANGELOG says so when that happens). The values are JSON, and `null` means "not set".

**Settings → Overview** shows staff the review queues, worker and catalog health, delivery failures, and source activity. **Settings → Jobs** shows task results, and Admins can request a catalog or tracker adapter run there.

| Setting | Default | Where | Meaning |
| --- | --- | --- | --- |
| `group.name` | `""` | First-run setup, **Settings → Group** | The group's name. Also the site name while `branding.site_name` is unset. |
| `claims.scopes` | `["movie", "season"]` | **Settings → Group**, "What members can claim" | Which kinds of work members can claim: movies, seasons or both. |
| `claims.manual_completion_role` | `"manager"` | **Settings → Group**, who may complete claims by hand | `"manager"` or `"admin"`. With `"admin"`, only admins complete a claim by hand; managers and members can request it. |
| `claims.active_limit` | `null` | **Settings → Group**, "Claim limit per member" | Most active claims one member may hold. `null`: no limit. |
| `claims.existing_release_rule` | `"warn"` | **Settings → Group**, "When a release already exists" | `warn`: the claim form shows the existing releases and asks to confirm. `block`: no claim on a variant that already has a release. |
| `claims.lifetime_days` | `null` | **Settings → Group**, "Days until a claim expires" | Days a claim lives without renewal before the worker expires it. `null`: claims never expire; setting it to `null` also drops the deadline of every active claim. |
| `claims.reminder_days` | `3` | **Settings → Group**, "Reminder, days before expiry" | Days before expiry when the member starts seeing the expiry notice on **My claims** and gets one inbox notice per deadline. `0` turns both off. |
| `matching.group_tags` | `[]` | **Settings → Release matching** | The group's release tags (compared without case). Releases with other tags are ignored. Empty: every sighting waits in review. Changing it matches the waiting and ignored sightings again. |
| `matching.untagged` | `"review"` | **Settings → Release matching**, "Names without a group tag" | A release name with no group tag at all: `"review"` sends it to review (it may be the group's, mistyped), `"ignore"` ignores it (the group always tags its releases). Changing it matches the waiting and ignored sightings again. |
| `matching.tolerance_hours` | `0` | **Settings → Release matching**, "Tolerance window (hours)" | Sightings published within this many hours of a claim's creation go to review instead of completing it. |
| `catalog.refresh_interval_hours` | `6` | **Settings → Catalog**, "Copy every (hours)" | Hours between catalog copies from TMDB-Service (1 to 168). |
| `branding.site_name` | `null` | **Settings → Branding**, "Site name" | Name in the header and page titles. `null`: `group.name`, else "Enc0re". |
| `branding.default_scheme` | `null` | **Settings → Branding**, "Default colour scheme" | `dark`, `light` or `system` for visitors who haven't chosen. `null`: dark. |
| `branding.logo` | `null` | **Settings → Branding** | File name of the uploaded logo in the media directory. |
| `branding.favicon` | `null` | **Settings → Branding** | File name of the uploaded favicon in the media directory. |
| `branding.background` | `null` | **Settings → Branding**, "Sign-in background" | File name of the uploaded picture behind the sign-in page and invite and reset links (up to 4 MB). |
| `branding.palette` | `null` | **Settings → Themes and CSS**, editing "Default" | The built-in theme's colours ([theming](theming.md)). `null`: the shipped palette. |
| `branding.default_theme` | `null` | **Settings → Themes and CSS**, "Default theme" | ID of the theme visitors get. `null`: the built-in "Default". |
| `branding.site_css` | `""` | **Settings → Themes and CSS**, "Site CSS" | CSS for every page, under the limits in [theming](theming.md). |
| `branding.personal_css` | `true` | **Settings → Themes and CSS** | Whether members may add personal CSS on their Account page (only they see it). |
| `branding.seasonal` | `"off"` | **Settings → Themes and CSS**, "Seasonal effects" | `off`, `snow` (falling snow on every page, sign-in included), or `auto` (snow from December 1 to January 1, by each visitor's own date). Members can turn it off on **Account**; nobody whose device asks for reduced motion sees it. |
| `branding.assets` | `[]` | **Settings → Themes and CSS**, "Files for CSS" | Uploaded fonts and images that CSS may reference (`/media/asset-…`). |
| `contribution.enabled` | `false` | **Settings → Contribution**, "Track contribution" | The contribution module (decision 0004). Off: its page, navigation and endpoints are hidden and blocked; entries are kept. |
| `contribution.window_days` | `42` | **Settings → Contribution**, "Points count for (days)" | Points count toward a member's active total for this many days, then fall off. Applies to everyone at once. |
| `contribution.rules` | `[{"label": "Default", "match": {}, "movie": 1.0, "episode": 0.5}]` | **Settings → Contribution**, "Point rules" | First matching rule wins: `match` (variant key pairs, e.g. `{"res": "2160p"}`), `movie` (points per movie), `episode` (points per episode of a season). The last rule matches everything and values both. |
| `contribution.round_up_seasons` | `false` | **Settings → Contribution**, "Round a season up to a whole point" | |
| `contribution.minimum` | `null` | **Settings → Contribution**, "Minimum active points" | `null`: no minimum, everyone is on track. |
| `contribution.grace_days` | `42` | **Settings → Contribution**, "New members' grace (days)" | Members who joined this recently show as "new" instead of at risk or below. |
| `contribution.warning_days` | `14` | **Settings → Contribution**, "Warn this many days ahead" | "At risk": on track now, below once the points falling off within this many days are gone. |
| `ops.points_report` | `null` | **Settings → Contribution**, "Weekly points report" | `null`: off. Otherwise `{"weekday": 0-6, "hour": 0-23}` in UTC (Monday is 0): the day and hour the `ops.points_report` event is sent to consumers that name it ([Completion events](../reference/contracts/completion-event.md#operator-events)). |
| `ops.points_report_last` | `null` | (kept by the worker) | When the last report was sent, or when the schedule was last changed. |
| `logs.retention_days` | `14` | **Settings → Logs**, "Keep entries for" | Log entries older than this many days are deleted by the worker's `log-retention` task. |
| `logs.max_rows` | `50000` | **Settings → Logs**, "Keep at most" | When more entries are stored, the oldest are deleted. Whichever limit is reached first applies. |
| `tools.enabled` | `false` | **Settings → Tools**, "Tools module" | The Tools module ([Tools module guide](../using/modules/tools.md)). Off: its page, navigation and endpoints are hidden and blocked; tools and releases are kept. |
| `tools.acknowledgments` | `true` | **Settings → Tools**, "Members confirm they're up to date" | Off: no "I'm up to date" ticks, nav count or important-release callout; recorded ticks are kept. |
| `forum.enabled` | `false` | **Settings → Forum**, "Forum module" | The forum ([forum module guide](../using/modules/forum.md)). Off: its pages, navigation, News notice and endpoints are hidden and blocked; categories, topics and posts are kept. |
| `requests.strip` | `true` | **Settings → Requests**, "Open requests strip" | The five best open tracker requests on the home page ([Requests module guide](../using/modules/requests.md)). Shown only while a request is open. The Requests page and the Requested badge stay either way. |
| `nav.hidden` | `[]` | **Settings → Navigation** | Header links that are hidden for everyone, managers included: any of `suggestions`, `requests`, `history`, `contribution`, `releases`, `stats`, `forum`, `lists`, `tools`, `docs`. Browse and My claims always show. A hidden page still opens by its URL. |
| `auth.require_two_factor` | `"off"` | **Settings → Sign-in**, "Require two-factor login" | `"off"`, `"managers"` or `"everyone"` ([two-factor login](../using/members/account.md#two-factor-login)). Someone it applies to who hasn't turned two-factor on can only set it up (and sign out) until they do. The UI labels `"managers"` as Staff and applies it to Admins and Managers. An Admin must enroll before applying a policy that requires two-factor for their own account. |

The variant profile (**Settings → Release variants**), themes, members, sources and claims are stored in their own tables rather than as settings. Members choose their own theme, colour scheme and personal CSS on the Account page.
