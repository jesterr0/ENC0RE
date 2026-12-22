# Tools

The Tools module is the group's software shelf: the tools it builds or maintains, with their downloads, versions and changelogs. It is **off by default**; an Admin turns it on under **Settings → Modules**.

## For members

**Tools** (`/tools`) lists the group's tools. Each entry shows the latest release with its downloads, versions and changelog, and a tick for **"I'm up to date"** — acknowledge that you've seen it. The nav badge counts updates you haven't confirmed (and important ones), so a new release is hard to miss.

## For staff

Managers **publish releases**: add a tool, then publish a version with its name, download link and changelog. Editing or deleting a release sends no event; publishing one does.

### Files

A release can carry up to 20 **files** of up to 128 MB each. Choose them in the release dialog; members download them from the **Tools** page. Files are private: a download needs a login or a member's [API token](../members/account.md). The announcement goes out once the release is published, so its files are there by then. Removing a file from a release, or deleting the release, deletes the file.

If an upload stops with an error about its size, the site's reverse proxy has a lower limit ([installation](../../operating/installation.md#5-https-with-a-reverse-proxy)).

### Plugins

A ZIP that holds a plugin is recognized by the `<app>-plugin.toml` in it, such as `nfoforge-plugin.toml`. The site is then also a **plugin repository** for that app: members install the plugin from inside the app, which tells them when there is an update.

To publish a plugin:

1. Add a tool for it (once).
2. Choose **New release** and pick the plugin's ZIP. The version is filled in from the plugin.
3. Write the changelog, which the app shows as what changed, and publish.

The release's version must be the plugin's own (a leading `v` is fine). A compiled plugin has one ZIP per system, all in the same release. If the files inside don't say which system they are for, the ZIP's name must, such as `my-plugin-1.0-cp313-win_amd64.zip`.

To install one, a member:

1. Creates a **read-only** token on **Account → API tokens**.
2. Adds the address shown on the **Tools** page (`https://your-site/api/v1/plugins.json`) as a plugin repository in the app, with that token.

**Taking access away:** revoke the member's token under **Members**, or deactivate the member, which revokes all of their tokens. They can then no longer install or update. Plugins they already downloaded stay on their computer and keep working, unless the plugin itself checks membership with the read API. A member who resets their password or changes two-factor login needs a new token too.

## Settings

**Settings → Tools** (Admin for the module switch): the module itself, and the **acknowledgments** sub-toggle — whether members' "I'm up to date" ticks are tracked at all. Off: the page, navigation and endpoints are hidden and blocked; tools and releases are kept.

## Integration

Completion consumers can receive `tool.released` events (announced or not) to push new versions elsewhere — chat rooms, update checks. See the [completion consumer contract](../../reference/contracts/completion-event.md) and the [read API's `/tools` endpoint](../../reference/contracts/read-api.md) for your own tools to check the shelf programmatically.