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
			{#each result.items as item (`${item.tmdb_id}:${item.season_number}`)}
				<tr>
					<th scope="row">
						<a href={`/title/${item.media_type}/${item.tmdb_id}`}>{item.title ?? `TMDb ${item.tmdb_id}`}</a>
					</th>
					{#if mediaType === 'tv'}
						<td data-label="Season">
							{item.season_name ?? `Season ${item.season_number}`}
							{#if item.episode_count}<span class="muted"> · {item.episode_count} ep</span>{/if}
						</td>
					{/if}
					<td data-label="Year">{year(item.release_date)}</td>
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
	.table-wrapper {
		overflow: auto;
		max-inline-size: 100%;
		container-type: inline-size;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--surface);
	}
	table {
		width: 100%;
		border-collapse: separate;
		border-spacing: 0;
	}
	th,
	td {
		text-align: start;
		padding: 0.55rem 0.8rem;
		border-bottom: 1px solid var(--border);
	}
	thead th {
		position: sticky;
		inset-block-start: 0;
		z-index: 1;
		background: var(--surface);
		font-size: 0.85rem;
		color: var(--muted);
	}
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
		font-size: 0.9rem;
		margin-inline-start: 0.3rem;
	}
	.state {
		font-weight: 600;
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
	.visually-hidden {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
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
