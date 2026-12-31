<script lang="ts">
	// What every tracker calls one release, each name with a copy button. The
	// badges' hover text says the same; this also works by touch.
	// Stable hook for custom CSS (docs/operating/theming.md): .release-names.
	import type { SeenOn } from './api.ts';
	import CopyButton from './CopyButton.svelte';
	import { dateTime } from './format.ts';

	let {
		seen,
		name,
		firstSeen = null
	}: {
		seen: SeenOn[];
		/** The release's own name, for one no source has a sighting of. */
		name: string | null;
		/** Adds when the release was first seen. */
		firstSeen?: string | null;
	} = $props();

	const rows = $derived(
		seen.length
			? seen.map((s) => ({ label: s.source_label, name: s.name, withdrawn: s.withdrawn }))
			: name
				? [{ label: null, name, withdrawn: false }]
				: []
	);
</script>

{#if rows.length}
	<details class="release-names">
		<summary>Names</summary>
		<ul>
			{#each rows as row, i (i)}
				<li>
					{#if row.label}<span class="tracker">{row.label}{#if row.withdrawn}{' '}(withdrawn){/if}</span>{/if}
					<span class="copyable">
						<code>{row.name}</code>
						<CopyButton text={row.name} label={row.label ? `Copy the name on ${row.label}` : 'Copy the name'} />
					</span>
				</li>
			{/each}
		</ul>
		{#if firstSeen}<p class="muted">First seen {dateTime(firstSeen)}</p>{/if}
	</details>
{/if}

<style>
	@layer components {
		.release-names {
			font-size: var(--text-sm);
			min-inline-size: 0;
		}
		summary {
			inline-size: fit-content;
			color: var(--muted);
			cursor: pointer;
		}
		ul {
			list-style: none;
			margin: var(--space-1) 0 0;
			padding: 0;
			display: grid;
			gap: 0.2rem;
		}
		li {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: 0 var(--space-2);
		}
		.copyable {
			display: flex;
			align-items: center;
			gap: var(--space-1);
			min-inline-size: 0;
		}
		.tracker {
			color: var(--muted);
		}
		code {
			overflow-wrap: anywhere;
			min-inline-size: 0;
		}
		p {
			margin: var(--space-1) 0 0;
		}
		@media (pointer: coarse) {
			summary {
				padding-block: 0.6rem;
			}
		}
	}
</style>
