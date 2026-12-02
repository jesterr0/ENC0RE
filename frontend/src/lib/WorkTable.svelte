<script lang="ts">
	// Result table shared by Browse and Suggestions: one row per unit of work,
	// a Claim button, optional extra row actions, and a pager.
	import type { Snippet } from 'svelte';
	import type { BrowseItem, BrowsePage } from './api.ts';

	let {
		result,
		mediaType,
		pageSize,
		caption,
		loading = false,
		empty = 'Nothing matches these filters.',
		onclaim,
		onpage,
		extra
	}: {
		result: BrowsePage;
		mediaType: 'movie' | 'tv';
		pageSize: number;
		caption: string;
		loading?: boolean;
		empty?: string;
		onclaim: (item: BrowseItem) => void;
		onpage: (page: number) => void;
		extra?: Snippet<[BrowseItem]>;
	} = $props();

	const STATE_LABEL = { open: 'Needs work', claimed: 'Claimed', released: 'Released' } as const;
	const totalPages = $derived(Math.max(1, Math.ceil(result.total / pageSize)));
	const captionId = $props.id();

	function year(date: string | null) {
		return date ? date.slice(0, 4) : '—';
	}

	/** A season's own air year; the series' first air year when it has none. */
	function itemYear(item: BrowseItem) {
		return year(item.air_date ?? item.release_date);
	}

	// Rows come sorted by series then season, so a series' seasons on this page are
	// adjacent. Series with several seasons collapse under one expandable row.
	type Group = { key: string; items: BrowseItem[] };
	const groups = $derived.by(() => {
		const out: Group[] = [];
		for (const item of result.items) {
			const last = out.at(-1);
			if (mediaType === 'tv' && last && last.items[0].tmdb_id === item.tmdb_id) last.items.push(item);
			else out.push({ key: `${item.tmdb_id}:${item.season_number}`, items: [item] });
		}
		return out;
	});
	let expanded = $state<Record<string, boolean>>({});

	function yearRange(items: BrowseItem[]) {
		const years = items.map(itemYear).filter((y) => y !== '—').sort();
		if (!years.length) return '—';
		return years[0] === years.at(-1) ? years[0] : `${years[0]}–${years.at(-1)}`;
	}

	function summary(items: BrowseItem[]) {
		return (['open', 'claimed', 'released'] as const)
			.map((state) => [state, items.filter((i) => i.state === state).length] as const)
			.filter(([, n]) => n > 0);
	}

	function name(item: BrowseItem) {
		const title = item.title ?? `TMDb ${item.tmdb_id}`;
		return item.season_number !== null ? `${title}, season ${item.season_number}` : title;
	}
</script>

<p class="muted" aria-live="polite">
	{result.total.toLocaleString()} result{result.total === 1 ? '' : 's'}
	{#if loading}· updating…{/if}
</p>

<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<div class="table-wrapper" tabindex="0" role="region" aria-labelledby={captionId}>
	<table>
		<caption id={captionId} class="visually-hidden">
			{caption}, page {result.page} of {totalPages}
		</caption>
		<thead>
			<tr>
				<th scope="col">Title</th>
				{#if mediaType === 'tv'}<th scope="col">Season</th>{/if}
				<th scope="col">Year</th>
				<th scope="col">State</th>
				<th scope="col"><span class="visually-hidden">Actions</span></th>
			</tr>
		</thead>
		<tbody>
			{#each groups as group (group.key)}
				{@const head = group.items[0]}
				{@const many = group.items.length > 1}
				{@const open = !!expanded[group.key]}
				{#if many}
					<tr class="series">
						<th scope="row">
							<span class="series-title">
							<button
								type="button"
								class="disclosure"
								aria-expanded={open}
								aria-controls={group.items.map((i) => `${captionId}-${i.tmdb_id}-${i.season_number}`).join(' ')}
								onclick={() => (expanded[group.key] = !open)}
							>
								<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5 10.5 8 6 12.5" /></svg>
								<span class="visually-hidden">{open ? 'Hide' : 'Show'} seasons of</span>
							</button>
							<a href={`/title/tv/${head.tmdb_id}`}>{head.title ?? `TMDb ${head.tmdb_id}`}</a>
							</span>
						</th>
						<td data-label="Seasons">{group.items.length} seasons</td>
						<td data-label="Year">{yearRange(group.items)}</td>
						<td data-label="State">
							{#each summary(group.items) as [state, n], i (state)}
								{#if i > 0}<span class="subtle"> · </span>{/if}<span class="state state-{state}"
									>{n} {STATE_LABEL[state].toLowerCase()}</span
								>
							{/each}
						</td>
						<td></td>
					</tr>
				{/if}
				{#each group.items as item (`${item.tmdb_id}:${item.season_number}`)}
				<tr
					id={`${captionId}-${item.tmdb_id}-${item.season_number}`}
					class:child={many}
					hidden={many && !open}
				>
					<th scope="row">
						{#if many}
							<span class="visually-hidden">{item.title ?? `TMDb ${item.tmdb_id}`}</span>
						{:else}
							<a href={`/title/${item.media_type}/${item.tmdb_id}`}>{item.title ?? `TMDb ${item.tmdb_id}`}</a>
						{/if}
					</th>
					{#if mediaType === 'tv'}
						<td data-label="Season">
							{item.season_name ?? `Season ${item.season_number}`}
							{#if item.episode_count}<span class="muted"> · {item.episode_count} ep</span>{/if}
						</td>
					{/if}
					<td data-label="Year">{itemYear(item)}</td>
					<td data-label="State">
						<span class="state state-{item.state}">{STATE_LABEL[item.state]}</span>
						{#if item.claimed_by}<span class="muted"> by {item.claimed_by}</span>{/if}
					</td>
					<td class="row-action">
						{#if item.state !== 'claimed'}
							<button type="button" class="small" aria-label={`Claim ${name(item)}`}
								onclick={() => onclaim(item)}>Claim</button>
						{/if}
						{@render extra?.(item)}
					</td>
				</tr>
				{/each}
			{:else}
				<tr><td colspan="5" class="muted">{empty}</td></tr>
			{/each}
		</tbody>
	</table>
</div>

<nav class="pager" aria-label="Pagination">
	<button class="secondary" disabled={result.page <= 1} onclick={() => onpage(result.page - 1)}>
		Previous
	</button>
	<span>Page {result.page} of {totalPages}</span>
	<button class="secondary" disabled={result.page >= totalPages} onclick={() => onpage(result.page + 1)}>
		Next
	</button>
</nav>

<style>
	tbody th {
		font-weight: 550;
	}
	tbody th a {
		color: inherit;
	}
	.row-action {
		text-align: end;
		white-space: nowrap;
	}
	.row-action :global(button) {
		padding: 0.2rem 0.7rem;
		font-size: var(--text-sm);
		margin-inline-start: 0.3rem;
	}
	.state {
		font-weight: 600;
	}
	.series-title {
		display: flex;
		align-items: center;
		gap: var(--space-2);
	}
	.disclosure {
		display: grid;
		place-items: center;
		padding: 0.15rem;
		border: 0;
		background: transparent;
		color: var(--muted);
	}
	.disclosure svg {
		inline-size: 1rem;
		block-size: 1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 2;
		stroke-linecap: round;
		stroke-linejoin: round;
		transition: rotate 150ms;
	}
	.disclosure[aria-expanded='true'] svg {
		rotate: 90deg;
	}
	@media (prefers-reduced-motion: reduce) {
		.disclosure svg {
			transition: none;
		}
	}
	/* Seasons under an expanded series: indented, with a guide line. */
	tr.child > th {
		border-inline-start: 3px solid var(--border);
	}
	tr.child > td:first-of-type {
		padding-inline-start: var(--space-5);
	}
	.state-open {
		color: var(--accent);
	}
	.state-released {
		color: var(--muted);
	}
	.pager {
		display: flex;
		gap: 1rem;
		align-items: center;
		justify-content: center;
		margin-block: 1rem;
	}

	/* Narrow containers: stack each row into a card with inline labels. */
	@container (width < 600px) {
		table,
		thead,
		tbody,
		tr,
		th,
		td {
			display: block;
		}
		thead {
			display: none;
		}
		tr {
			border-bottom: 1px solid var(--border);
			padding-block: 0.4rem;
		}
		th,
		td {
			border: 0;
			padding-block: 0.15rem;
		}
		td[data-label]::before {
			content: attr(data-label) ': ';
			color: var(--muted);
		}
		.row-action {
			text-align: start;
		}
	}
</style>
