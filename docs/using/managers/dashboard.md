# Operations dashboard

The staff's day-to-day pages: what needs attention, how the machine is doing, and what the worker is delivering. Staff-only; admins additionally get the settings pages covered in [Group settings](settings.md).

## Overview

**Manage → Overview** (`/settings/overview`) is the health picture at a glance:

- **Review queues** — sightings waiting for matching, unmatched tracker requests, claims with outdated variants — each with its **oldest age**, so a stuck queue is obvious.
- **Worker status** — is the worker alive and what it's doing.
- **Catalog status** — when the catalog projection last refreshed.
- **Consumers and sources** — completion consumers and release sources with their health; a failing consumer shows here and under Deliveries.
- **Extensions** — what an extension says about itself, such as an IRC bot's connection ([status reports](../../reference/contracts/release-source.md#status-reports)). A report that stops arriving shows as **Down**, so a dead extension doesn't look healthy. The section is hidden when no extension reports.
- **Source jobs** — the heartbeats your long-running sources report ([release source contract](../../reference/contracts/release-source.md#scheduled-jobs)); a source is reported offline after 60 seconds without one.

When an enabled source's job fails, its adapter goes offline, or an extension is down, staff see a red notice under the header on every page, and a red count on **Manage → Overview**. **Dismiss** hides the notice in that tab until the problems change; the count stays until they are solved.

## Jobs

**Settings → Jobs** (`/settings/jobs`) lists every scheduled job — catalog refresh, source jobs — with its status. Staff see the status; **Admins get "Run now"** buttons (including a catalog refresh, the same as `enc0re catalog-refresh` on the [CLI](../../reference/cli.md)).

**Settings → Logs** (admins) shows the warnings and errors behind a failed task: see [Logs](logs.md).

## Deliveries

**Releases → Deliveries** (`/releases/deliveries`) shows what the worker owes your [completion consumers](../../extensions/completion-consumer.md): **failed** deliveries (after 20 attempts, from 30 seconds doubling to 6 hours) and **pending** ones, with **Retry** — "the worker sends it shortly". A failed delivery never changed the claim; retrying is always safe, and consumers deduplicate on `event_id`.

## Activity log

**Manage → Activity** (`/activity`) is the audit trail: who changed what, when — role changes, blocks, completions, source changes, member actions. Filters live in the URL. Every manager action in the app is recorded here.