<script lang="ts">
	// Poster cards for Browse and Suggestions: one card per movie or series, with
	// no season anywhere. A series' seasons on this page are summed up ("2 claimed ·
	// 1 released"); Claim opens the claim dialog, where the season is picked,
	// starting from the first one here still open to claim.
	import BlockedBadge from './BlockedBadge.svelte';
	import MemberName from './MemberName.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import RequestedBadge from './RequestedBadge.svelte';
	import SuggestionDetails from './SuggestionDetails.svelte';
	import * as Tooltip from './components/ui/tooltip/index.ts';
	import type { Snippet } from 'svelte';
	import type { BrowseItem } from './api.ts';
	import Poster from './Poster.svelte';
	import { STATE_LABEL, claimTarget, itemYear, summary, yearRange, type WorkGroup } from './work.ts';

	let {
		groups,
		mediaType,
		empty,
		onclaim,
		extra
	}: {
		groups: WorkGroup[];
		mediaType: 'movie' | 'tv';
		empty: string;
		onclaim: (item: BrowseItem) => void;
		extra?: Snippet<[BrowseItem[]]>;
	} = $props();

	// Cards whose title is cut off by the two-line clamp, by group key. Only those
	// get a tooltip with the full title.
	let clamped = $state<Record<string, boolean>>({});

	function watchClamp(node: HTMLElement, key: string) {
		const check = () => (clamped[key] = node.scrollHeight > node.clientHeight + 1);
		check();
		// A resize or a late font load can change where the title wraps.
		const observer = new ResizeObserver(check);
		observer.observe(node);
		document.fonts?.ready.then(check);
		return { destroy: () => observer.disconnect() };
	}
</script>

{#snippet status(item: BrowseItem)}
	{#if item.state !== 'open' || item.blocked_reason || item.request || item.listed === false}
		<p class="status">
			{#if item.state !== 'open'}<span class="state state-{item.state}">{STATE_LABEL[item.state]}</span>{/if}
			{#if item.claimed_by}<span class="muted"> by <MemberName name={item.claimed_by} /></span>{/if}
			{#if item.listed === false}<NotOnTmdb />{/if}
			{#if item.blocked_reason}<BlockedBadge reason={item.blocked_reason} />{/if}
			{#if item.request}<RequestedBadge request={item.request} />{/if}
		</p>
	{/if}
{/snippet}

{#if groups.length === 0}
	<p class="muted">{empty}</p>
{:else}
	<Tooltip.Provider delayDuration={400}>
	<ul class="cards" role="list">
		{#each groups as group, index (group.key)}
			{@const head = group.items[0]}
			{@const title = head.title ?? `TMDb ${head.tmdb_id}`}
			{@const target = claimTarget(group.items)}
			<li>
				<article class="work-card">
					<!-- The first card is the likely LCP image; the first row loads eagerly. -->
					<!-- The title below is the link for keyboards and screen readers; this one repeats it. -->
					<a class="poster-link" href={`/title/${head.media_type}/${head.tmdb_id}`} tabindex="-1" aria-hidden="true">
						<Poster
							path={head.poster_path}
							sizes="(max-width: 36rem) 45vw, 12rem"
							priority={index === 0 ? 'high' : index < 6 ? 'eager' : 'lazy'}
						/>
					</a>
					<header>
						<h3 use:watchClamp={group.key}>
							<Tooltip.Root disabled={!clamped[group.key]}>
								<Tooltip.Trigger>
									{#snippet child({ props })}
										<a {...props} class="title-link" href={`/title/${head.media_type}/${head.tmdb_id}`}>{title}</a>
									{/snippet}
								</Tooltip.Trigger>
								<Tooltip.Content>{title}</Tooltip.Content>
							</Tooltip.Root>
						</h3>
						<p class="meta">
							{#if mediaType === 'tv'}
								Series · {yearRange(group.items)}
							{:else}
								Movie · {itemYear(head)}
							{/if}
						</p>
					</header>
					<div class="body">
						{#if head.reason}
							<SuggestionDetails items={group.items} />
						{:else if group.items.length === 1}
							{@render status(head)}
						{:else}
							{@const requested = group.items.filter((i) => i.request).length}
							{#if summary(group.items).length || requested}
								<p class="summary">
									{#each summary(group.items) as [state, n], i (state)}
										{#if i > 0}<span class="subtle"> · </span>{/if}<span class="state state-{state}"
											>{n} {STATE_LABEL[state].toLowerCase()}</span
										>
									{/each}
									{#if requested}{#if summary(group.items).length}<span class="subtle"> · </span>{/if}<span
											class="requested">{requested} requested</span
										>{/if}
								</p>
							{/if}
						{/if}
						<footer>
							{#if target}
								<button type="button" class="small" aria-label={`Claim ${title}`}
									onclick={() => onclaim(target)}>Claim</button>
							{/if}
							{@render extra?.(group.items)}
						</footer>
					</div>
				</article>
			</li>
		{/each}
	</ul>
	</Tooltip.Provider>
{/if}

<style>
	@layer components {
		/*
		 * Every card spans three rows of the grid (poster, title and meta, body) and
		 * hands them to its children as a subgrid, so the cards in a row share row
		 * heights: a long title or a wrapped meta line pushes the same row down in
		 * every card beside it, and the bodies start on one line. The cards' own gap
		 * lives inside the subgrid; the space between card rows is each item's margin.
		 */
		.cards {
			display: grid;
			grid-template-columns: repeat(auto-fill, minmax(min(100%, 9.5rem), 1fr));
			column-gap: var(--space-4);
			margin: 0;
			padding: 0;
			list-style: none;
		}
		.cards > li {
			display: grid;
			/* minmax(0, 1fr), not the default auto column: a long nowrap label must not widen the card. */
			grid-template-columns: minmax(0, 1fr);
			grid-row: span 3;
			grid-template-rows: subgrid;
			margin-block-end: var(--space-4);
		}
		.work-card {
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-row: 1 / -1;
			grid-template-rows: subgrid;
			row-gap: var(--space-2);
			padding: var(--space-2);
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
			background: var(--surface);
		}
		/* Only the poster and the title link to the title page; the rest of the card is for its controls. */
		.title-link {
			color: inherit;
			text-decoration: none;
		}
		.title-link:hover {
			text-decoration: underline;
			text-underline-offset: 0.15em;
		}
		.poster-link {
			display: block;
			border-radius: var(--radius-sm);
		}
		.poster-link:hover {
			filter: brightness(1.1);
		}
		header {
			display: grid;
			gap: 0.1rem;
			padding-inline: var(--space-1);
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
			line-height: 1.3;
			display: -webkit-box;
			-webkit-box-orient: vertical;
			-webkit-line-clamp: 2;
			line-clamp: 2;
			overflow: hidden;
			text-wrap: balance;
		}
		.meta,
		.status,
		.summary {
			margin: 0;
			font-size: var(--text-sm);
		}
		.meta {
			color: var(--subtle);
		}
		/* The card's third row: the unit of work, with its actions pinned to the bottom. */
		.body {
			display: flex;
			flex-direction: column;
			gap: var(--space-2);
			padding-inline: var(--space-1);
		}
		.requested {
			color: var(--accent);
			font-weight: 600;
		}
		footer {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-2);
			margin-block-start: auto;
			padding: 0 0 var(--space-1);
		}
		.state {
			font-weight: 600;
		}
		.state-released {
			color: var(--muted);
		}
		button.small {
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
			/* A fast second click would otherwise select the label. */
			user-select: none;
		}
	}
</style>
