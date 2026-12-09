<script lang="ts">
	// Results shared by Browse and Suggestions: a poster card grid or a table (the
	// `view` URL parameter, cards by default), a Claim button per unit of work,
	// optional extra actions, and a pager. One entry per movie or series: a
	// series' seasons on the page are summed up, and the season is picked in the
	// claim dialog, never here.
	import type { Snippet } from 'svelte';
	import Segmented from './components/Segmented.svelte';
	import LayoutGrid from '@lucide/svelte/icons/layout-grid';
	import Table2 from '@lucide/svelte/icons/table-2';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import type { BrowseItem, BrowsePage } from './api.ts';
	import WorkCards from './WorkCards.svelte';
	import { STATE_LABEL, claimTarget, groupWork, summary, yearRange } from './work.ts';
	import BlockedBadge from './BlockedBadge.svelte';
	import MemberName from './MemberName.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import RequestedBadge from './RequestedBadge.svelte';
	import SuggestionDetails from './SuggestionDetails.svelte';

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
		extra?: Snippet<[BrowseItem[]]>;
	} = $props();

	// Browse doesn't count its results, so the total (and the last page) is known
	// only on the last page; Suggestions always sends it.
	const totalPages = $derived(
		result.total == null ? null : Math.max(1, Math.ceil(result.total / pageSize))
	);
	const pageLabel = $derived(
		totalPages == null ? `Page ${result.page}` : `Page ${result.page} of ${totalPages}`
	);
	const captionId = $props.id();
	const view = $derived(page.url.searchParams.get('view') === 'table' ? 'table' : 'cards');
	const groups = $derived(groupWork(result.items, mediaType));

	function setView(next: 'cards' | 'table') {
		const params = new URLSearchParams(page.url.searchParams.toString());
		if (next === 'cards') params.delete('view');
		else params.set('view', next);
		goto(`?${params}`, { replace: true, reset: false });
	}
</script>

<div class="toolbar">
	<p class="muted" aria-live="polite">
		{#if result.total != null}
			{result.total.toLocaleString()}
			{mediaType === 'tv' ? 'series' : result.total === 1 ? 'movie' : 'movies'}
			{#if loading}· updating…{/if}
		{:else if loading}
			Updating…
		{/if}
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
			{caption}, {pageLabel.toLowerCase()}
		</caption>
		<thead>
			<tr>
				<th scope="col">Title</th>
				<th scope="col">Year</th>
				<th scope="col">{caption === 'Suggestions' ? 'Why suggested' : 'State'}</th>
				<th scope="col"><span class="visually-hidden">Actions</span></th>
			</tr>
		</thead>
		<tbody>
			{#each groups as group (group.key)}
				{@const head = group.items[0]}
				{@const target = claimTarget(group.items)}
				{@const requested = group.items.filter((i) => i.request).length}
				<tr>
					<th scope="row">
						<a href={`/title/${head.media_type}/${head.tmdb_id}`}>{head.title ?? `TMDb ${head.tmdb_id}`}</a>
					</th>
					<td data-label="Year">{yearRange(group.items)}</td>
					<td data-label={head.reason ? 'Why suggested' : 'State'}>
						{#if head.reason}
							<SuggestionDetails items={group.items} />
						{:else if group.items.length === 1}
							{#if head.state !== 'open'}<span class="state state-{head.state}">{STATE_LABEL[head.state]}</span>{/if}
							{#if head.claimed_by}<span class="muted"> by <MemberName name={head.claimed_by} /></span>{/if}
							{#if head.listed === false}<NotOnTmdb />{/if}
							{#if head.blocked_reason}<BlockedBadge reason={head.blocked_reason} />{/if}
							{#if head.request}<RequestedBadge request={head.request} />{/if}
						{:else}
							{#each summary(group.items) as [state, n], i (state)}
								{#if i > 0}<span class="subtle"> · </span>{/if}<span class="state state-{state}"
									>{n} {STATE_LABEL[state].toLowerCase()}</span
								>
							{/each}
							{#if requested}{#if summary(group.items).length}<span class="subtle"> · </span>{/if}<span
									class="requested-count">{requested} requested</span
								>{/if}
						{/if}
					</td>
					<td class="row-action">
						{#if target}
							<button type="button" class="small" aria-label={`Claim ${head.title ?? `TMDb ${head.tmdb_id}`}`}
								onclick={() => onclaim(target)}>Claim</button>
						{/if}
						{@render extra?.(group.items)}
					</td>
				</tr>
			{:else}
				<tr><td colspan="4" class="muted">{empty}</td></tr>
			{/each}
		</tbody>
	</table>
</div>
{/if}

<nav class="pager" aria-label="Pagination">
	<button class="secondary" disabled={result.page <= 1} onclick={() => onpage(result.page - 1)}>
		Previous
	</button>
	<span>{pageLabel}</span>
	<button class="secondary" disabled={!result.has_more} onclick={() => onpage(result.page + 1)}>
		Next
	</button>
</nav>

<style>
	@layer components {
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
	}
</style>
