# Enc0re

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears on your trackers.

Enc0re stays group-agnostic: the catalog comes from your [TMDB-Service](https://github.com/jessielw/TMDB-Service) copy, trackers connect through adapters you write against open contracts, and nothing about your group's name, trackers or rules is baked in.

## Use it

The user guide, for everyone signed in:

- [How Enc0re works](using/concepts.md) — claims, variants, matching, sources, roles.
- For members: [Browse and claim](using/members/browse-and-claim.md) · [My claims](using/members/my-claims.md) · [Account](using/members/account.md)
- For managers and admins: [Operations dashboard](using/managers/dashboard.md) · [Sources](using/managers/sources.md) · [Review queue](using/managers/review.md) · [Members](using/managers/members.md) · [Group settings](using/managers/settings.md)
- Optional modules: [Forum](using/modules/forum.md) · [Tools](using/modules/tools.md) · [Contribution](using/modules/contribution.md) · [Requests](using/modules/requests.md)

## Run it

Installation and operations:

- [Installation](operating/installation.md) — Docker Compose, TMDB-Service, HTTPS, first run.
- [Upgrading](operating/upgrading.md) · [Backups](operating/backups.md)
- [Configuration](operating/configuration.md) — every environment variable and instance setting.
- [Theming](operating/theming.md) — branding, themes, site and personal CSS.

## Extend it

Adapters connect Enc0re to your trackers — written outside the core, against versioned contracts:

- [Writing and installing extensions](extensions/index.md) — the overview and the registration format.
- [Build a release source](extensions/release-source.md) · [Build a completion consumer](extensions/completion-consumer.md)
- [Testing](extensions/testing.md) with the adapter test kit · [Deploying](extensions/deploying.md)
- Reference contracts: [release source](reference/contracts/release-source.md) · [completion events](reference/contracts/completion-event.md) · [registration](reference/contracts/extensions.md) · [read API](reference/contracts/read-api.md)

## Reference

- [Command line](reference/cli.md) — every `enc0re` subcommand.
- [Architecture decisions](reference/decisions/0001-catalog-boundary.md) — the design records behind the contracts.