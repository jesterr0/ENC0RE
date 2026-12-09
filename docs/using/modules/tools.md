# Tools

The Tools module is the group's software shelf: the tools it builds or maintains, with their downloads, versions and changelogs. It is **off by default**; an Admin turns it on under **Settings → Modules**.

## For members

**Tools** (`/tools`) lists the group's tools. Each entry shows the latest release with its downloads, versions and changelog, and a tick for **"I'm up to date"** — acknowledge that you've seen it. The nav badge counts updates you haven't confirmed (and important ones), so a new release is hard to miss.

## For staff

Managers **publish releases**: add a tool, then publish a version with its name, download link and changelog. Editing or deleting a release sends no event; publishing one does.

## Settings

**Settings → Tools** (Admin for the module switch): the module itself, and the **acknowledgments** sub-toggle — whether members' "I'm up to date" ticks are tracked at all. Off: the page, navigation and endpoints are hidden and blocked; tools and releases are kept.

## Integration

Completion consumers can receive `tool.released` events (announced or not) to push new versions elsewhere — chat rooms, update checks. See the [completion consumer contract](../../reference/contracts/completion-event.md) and the [read API's `/tools` endpoint](../../reference/contracts/read-api.md) for your own tools to check the shelf programmatically.