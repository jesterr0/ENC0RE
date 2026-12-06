<script lang="ts">
	// Results shared by Browse and Suggestions: a poster card grid or a table (the
	// `view` URL parameter, cards by default), a Claim button per unit of work,
	// optional extra actions, and a pager. A series' seasons group together.
	import type { Snippet } from 'svelte';
	import Segmented from './components/Segmented.svelte';
	import LayoutGrid from '@lucide/svelte/icons/layout-grid';
	import Table2 from '@lucide/svelte/icons/table-2';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import type { BrowseItem, BrowsePage } from './api.ts';
	import WorkCards from './WorkCards.svelte';
	import { STATE_LABEL, groupWork, itemName, itemYear, summary, yearRange } from './work.ts';
	import BlockedBadge from './BlockedBadge.svelte';
	import MemberName from './MemberName.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import RequestedBadge from './RequestedBadge.svelte';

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

	const totalPages = $derived(Math.max(1, Math.ceil(result.total / pageSize)));
	const captionId = $props.id();
	const view = $derived(page.url.searchParams.get('view') === 'table' ? 'table' : 'cards');
	const groups = $derived(groupWork(result.items, mediaType));
	let expanded = $state<Record<string, boolean>>({});

	function setView(next: 'cards' | 'table') {
		const params = new URLSearchParams(page.url.searchParams.toString());
		if (next === 'cards') params.delete('view');
		else params.set('view', next);
		goto(`?${params}`, { replace: true, reset: false });
	}
</script>

<div class="toolbar">
	<p class="muted" aria-live="polite">
		{result.total.toLocaleString()}
		{mediaType === 'tv' ? 'series' : result.total === 1 ? 'movie' : 'movies'}
		{#if loading}· updating…{/if}
	</p>
	<Segmented label="View" value={view} onchange={setView} options={[
		{ value: 'cards', label: 'Cards', icon: LayoutGrid },
		{ value: 'table', label: 'Table', icon: Table2 }
	]} />
</div>

{#if view === 'cards'}
	<WorkCards {groups} {mediaType} {empty} {onclaim} {extra} />
{:else}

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
							{#if group.items.some((i) => i.request)}<span class="subtle"> · </span><span
									class="requested-count">{group.items.filter((i) => i.request).length} requested</span
								>{/if}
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
							{#if item.listed === false}<NotOnTmdb />{/if}
							{#if item.episode_count}<span class="muted"> · {item.episode_count} ep</span>{/if}
						</td>
					{/if}
					<td data-label="Year">{itemYear(item)}</td>
					<td data-label="State">
						{#if item.state !== 'open'}<span class="state state-{item.state}">{STATE_LABEL[item.state]}</span>{/if}
						{#if item.claimed_by}<span class="muted"> by <MemberName name={item.claimed_by} /></span>{/if}
						{#if item.blocked_reason}<BlockedBadge reason={item.blocked_reason} />{/if}
						{#if item.request}<RequestedBadge request={item.request} />{/if}
					</td>
					<td class="row-action">
						{#if item.state !== 'claimed' && !item.blocked_reason}
							<button type="button" class="small" aria-label={`Claim ${itemName(item)}`}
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
{/if}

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
		user-select: none;
		padding: 0.2rem 0.7rem;
		font-size: var(--text-sm);
		margin-inline-start: 0.3rem;
	}
	.toolbar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-4);
		margin-block: var(--space-4) var(--space-3);
	}
	.toolbar p {
		margin: 0;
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
	.requested-count {
		color: var(--accent);
		font-weight: 600;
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
