# Logs

**Settings → Logs** (`/settings/logs`) lists the warnings and errors that Encore's own processes recorded, so a failure no longer means reading `docker compose logs`. **Admins only**: a traceback can show internals that managers don't need.

## What is recorded

- **Web** and **worker** entries at **warning** level and above, including the traceback of an unhandled error in the web server and of a failed worker task.
- **Extensions** that report their own warnings and errors ([log reports](../../reference/contracts/release-source.md#log-reports)), listed under the source's name. Each source can store 600 entries an hour.
- Nothing else is kept: ordinary progress messages stay in the container's output, which is unchanged. Set [`ENC0RE_LOG_DB_LEVEL`](../../operating/configuration.md) to `INFO` or `ERROR` to change the lowest level stored.
- The same message repeating within a minute is stored once, with a count (**×12**) and its last time, so one broken thing can't flood the list. Numbers in a message are ignored when comparing.

Secrets are removed before an entry is stored: tokens, authorization headers and cookies, passwords, webhook URLs, and the invite and reset links. That is best effort, so look at an entry before pasting it somewhere public.

If the database is unreachable, entries are dropped (one line goes to the container's output). The viewer is not a replacement for the container log when the database is the problem.

## Reading the list

Newest first. Filter by **level** (a minimum), **component**, **text** (in the message or traceback, 100 characters at most; no patterns) and **dates**. The filters are in the address, so a view can be linked: the [Overview](dashboard.md)'s "Worker warnings and errors" and each extension card's "Warnings and errors" open the matching entries. **Load older** reads further back. The copy button copies one entry with its traceback.

## How long entries are kept

Under the list, admins set **days** (14 by default) and **entries** (50,000). Whichever limit is reached first applies; the worker's **Remove old log entries** task (see [Jobs](dashboard.md#jobs)) removes the rest. Changes are recorded in the [activity log](dashboard.md#activity-log).
