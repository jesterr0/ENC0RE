<script lang="ts">
	// A title's releases: a table, best quality first, or one line each where
	// there is no room for the columns. Stable hooks for custom CSS
	// (docs/operating/theming.md): .release-table, .release-line.
	import type { TitleHistory } from './api.ts';
	import ReleaseNames from './ReleaseNames.svelte';
	import { bestFirst, releaseLine, seasonShort } from './releases.ts';
	import SeenBadges from './SeenBadges.svelte';

	let {
		releases,
		sources,
		series,
		labelledby
	}: {
		releases: TitleHistory['releases'];
		sources: { name: string; label: string }[];
		series: boolean;
		labelledby: string;
	} = $props();

	const rows = $derived(bestFirst(releases));
	const COLUMNS = [
		['Resolution', 'resolution'],
		['HDR', 'dynamic_range'],
		['Source', 'source'],
		['Video', 'video'],
		['Audio', 'audio'],
		['Cut', 'cut'],
		['Version', 'version']
	] as const;
</script>

<div class="release-list">
	<table class="release-table" aria-labelledby={labelledby}>
		<thead>
			<tr>
				{#if series}<th scope="col">Season</th>{/if}
				{#each COLUMNS as [label] (label)}<th scope="col">{label}</th>{/each}
				<th scope="col">Seen on</th>
			</tr>
		</thead>
		{#each rows as r (r.id)}
			<tbody>
				<tr>
					{#if series}<td>{seasonShort(r.season_number) ?? '–'}</td>{/if}
					{#each COLUMNS as [label, key] (label)}
						<td>{#if r.details[key]}{r.details[key]}{:else}<span class="muted" aria-hidden="true">–</span>{/if}</td>
					{/each}
					<td class="seen"><SeenBadges {sources} seen={r.seen_on} /></td>
				</tr>
				<tr class="names">
					<td colspan={COLUMNS.length + (series ? 2 : 1)}>
						<ReleaseNames seen={r.seen_on} name={r.name} firstSeen={r.first_seen_at} />
					</td>
				</tr>
			</tbody>
		{/each}
	</table>

	<ul class="lines" aria-labelledby={labelledby}>
		{#each rows as r (r.id)}
			<li>
				<span>
					{#if series}<span class="muted">{seasonShort(r.season_number)} ·</span>{/if}
					<strong class="release-line">{releaseLine(r)}</strong>
				</span>
				<SeenBadges {sources} seen={r.seen_on} />
				<ReleaseNames seen={r.seen_on} name={r.name} firstSeen={r.first_seen_at} />
			</li>
		{/each}
	</ul>
</div>

<style>
	@layer components {
		.release-list {
			container-type: inline-size;
		}
		.release-table {
			inline-size: 100%;
			border-collapse: collapse;
		}
		th {
			padding: var(--space-1) var(--space-3) var(--space-1) 0;
			text-align: start;
			font-size: var(--text-sm);
			font-weight: 600;
			color: var(--muted);
			white-space: nowrap;
		}
		td {
			padding: var(--space-2) var(--space-3) 0 0;
			vertical-align: baseline;
			border: 0;
			background: none;
		}
		tbody {
			border-block-start: 1px solid var(--border);
		}
		.seen {
			padding-inline-end: 0;
		}
		.names td {
			padding-block: 0.1rem var(--space-2);
		}
		.lines {
			display: none;
			list-style: none;
			margin: 0;
			padding: 0;
		}
		.lines li {
			display: grid;
			gap: 0.35rem;
			padding-block: var(--space-2);
			border-block-start: 1px solid var(--border);
		}
		@container (width < 46rem) {
			.release-table {
				display: none;
			}
			.lines {
				display: grid;
			}
		}
	}
</style>
