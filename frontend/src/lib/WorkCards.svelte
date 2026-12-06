<script lang="ts">
	// Poster cards for Browse and Suggestions: one card per movie, or per series with
	// its seasons on this page listed inside (each with its own Claim button).
	import BlockedBadge from './BlockedBadge.svelte';
	import MemberName from './MemberName.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import RequestedBadge from './RequestedBadge.svelte';
	import type { Snippet } from 'svelte';
	import type { BrowseItem } from './api.ts';
	import Poster from './Poster.svelte';
	import {
		STATE_LABEL,
		itemName,
		itemYear,
		seasonLabel,
		summary,
		yearRange,
		type WorkGroup
	} from './work.ts';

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
		extra?: Snippet<[BrowseItem]>;
	} = $props();

	const COLLAPSED = 4;
	let showAll = $state<Record<string, boolean>>({});
</script>

{#if groups.length === 0}
	<p class="muted">{empty}</p>
{:else}
	<ul class="cards" role="list">
		{#each groups as group, index (group.key)}
			{@const head = group.items[0]}
			{@const title = head.title ?? `TMDb ${head.tmdb_id}`}
			{@const all = showAll[group.key] || group.items.length <= COLLAPSED + 1}
			<li>
				<article class="work-card">
					<!-- The first card is the likely LCP image; the first row loads eagerly. -->
					<Poster
						path={head.poster_path}
						sizes="(max-width: 36rem) 45vw, 12rem"
						priority={index === 0 ? 'high' : index < 6 ? 'eager' : 'lazy'}
					/>
					<header>
						<h3><a class="card-link" href={`/title/${head.media_type}/${head.tmdb_id}`}>{title}</a></h3>
						<p class="meta">
							{#if mediaType === 'tv'}
								{group.items.length === 1 ? seasonLabel(head) : `${group.items.length} seasons`} ·
								{yearRange(group.items)}
							{:else}
								Movie · {itemYear(head)}
							{/if}
						</p>
					</header>
					{#if mediaType === 'movie' || group.items.length === 1}
						{#if head.state !== 'open' || head.blocked_reason || head.request}
							<p class="status">
								{#if head.state !== 'open'}<span class="state state-{head.state}">{STATE_LABEL[head.state]}</span>{/if}
								{#if head.claimed_by}<span class="muted"> by <MemberName name={head.claimed_by} /></span>{/if}
								{#if head.blocked_reason}<BlockedBadge reason={head.blocked_reason} />{/if}
								{#if head.request}<RequestedBadge request={head.request} />{/if}
							</p>
						{/if}
						<footer>
							{#if head.state !== 'claimed' && !head.blocked_reason}
								<button type="button" class="small" aria-label={`Claim ${itemName(head)}`}
									onclick={() => onclaim(head)}>Claim</button>
							{/if}
							{@render extra?.(head)}
						</footer>
					{:else}
						<div class="seasons">
							{#if summary(group.items).length}
								<p class="summary">
									{#each summary(group.items) as [state, n], i (state)}
										{#if i > 0}<span class="subtle"> · </span>{/if}<span class="state state-{state}"
											>{n} {STATE_LABEL[state].toLowerCase()}</span
										>
									{/each}
								</p>
							{/if}
							<ul role="list">
								{#each all ? group.items : group.items.slice(0, COLLAPSED) as item (item.season_number)}
									<li>
										<span class="season">
											{seasonLabel(item)}
											{#if item.listed === false}<NotOnTmdb />{/if}
											{#if item.blocked_reason}<BlockedBadge reason={item.blocked_reason} />{/if}
											{#if item.request}<RequestedBadge request={item.request} />{/if}
											{#if !seasonLabel(item).includes(itemYear(item))}<span class="subtle"
													>{itemYear(item)}</span
												>{/if}
										</span>
										{#if item.state === 'claimed'}
											<span class="muted" title={`Claimed by ${item.claimed_by}`}><MemberName name={item.claimed_by ?? ''} /></span>
										{:else if item.state === 'released'}
											<span class="state state-released">Released</span>
										{/if}
										{#if item.state !== 'claimed' && !item.blocked_reason}
											<button type="button" class="small" aria-label={`Claim ${itemName(item)}`}
												onclick={() => onclaim(item)}>Claim</button>
										{/if}
										{@render extra?.(item)}
									</li>
								{/each}
							</ul>
							{#if !all}
								<button type="button" class="link" onclick={() => (showAll[group.key] = true)}>
									Show all {group.items.length} seasons<span class="visually-hidden"> of {title}</span>
								</button>
							{/if}
						</div>
					{/if}
				</article>
			</li>
		{/each}
	</ul>
{/if}

<style>
	.cards {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(100%, 9.5rem), 1fr));
		gap: var(--space-4);
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.cards > li {
		display: grid;
	}
	.work-card {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		padding: var(--space-2);
		border: 1px solid var(--border);
		border-radius: var(--radius-md);
		background: var(--surface);
		container-type: inline-size;
	}
	/* The title link covers the whole card; real controls sit above it. */
	.card-link {
		color: inherit;
		text-decoration: none;
	}
	.card-link::after {
		content: '';
		position: absolute;
		inset: 0;
		border-radius: inherit;
	}
	.card-link:focus-visible {
		outline: none;
	}
	.work-card:has(.card-link:focus-visible) {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.work-card:has(.card-link:hover) {
		border-color: var(--subtle);
	}
	.work-card :is(button, a:not(.card-link), [title]) {
		position: relative;
		z-index: 1;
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
	.status,
	.seasons {
		padding-inline: var(--space-1);
	}
	footer {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2);
		margin-block-start: auto;
		padding: 0 var(--space-1) var(--space-1);
	}
	.seasons ul {
		margin: var(--space-1) 0 0;
		padding: 0;
		list-style: none;
		display: grid;
		gap: 0.15rem;
		font-size: var(--text-sm);
	}
	.seasons li {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.1rem var(--space-2);
		padding-block: 0.2rem;
		border-top: 1px solid var(--border);
	}
	.season {
		flex: 1;
		min-inline-size: 0;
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
	}
	button.link {
		padding: 0;
		border: 0;
		background: none;
		color: var(--accent);
		text-decoration: underline;
		font-size: var(--text-sm);
	}
</style>
