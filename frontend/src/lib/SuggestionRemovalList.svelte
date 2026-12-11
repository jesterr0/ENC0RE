<script lang="ts">
	import { dateTime } from '#lib/format.ts';
	import { onMount } from 'svelte';
	import { api, ApiError, type RemovalDecision, type SuggestionRemoval } from './api.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import { inboxUpdates } from './inbox.svelte.ts';

	let { view, onchange }: { view: 'pending' | 'removed'; onchange?: () => void } = $props();
	const PAGE_SIZE = 25;
	const feedback = new Feedback();
	let rows = $state<SuggestionRemoval[] | null>(null);
	let total = $state(0);
	let page = $state(1);
	let busy = $state(false);
	const pages = $derived(Math.max(1, Math.ceil(total / PAGE_SIZE)));
	const heading = $derived(view === 'pending' ? 'Suggestion removal requests' : 'Removed suggestions');
	const headingId = $props.id();

	async function load(target: number) {
		let result = await api.suggestionRemovals(view, target, PAGE_SIZE);
		const lastPage = Math.max(1, Math.ceil(result.total / PAGE_SIZE));
		if (target > lastPage) {
			target = lastPage;
			result = await api.suggestionRemovals(view, target, PAGE_SIZE);
		}
		rows = result.items;
		total = result.total;
		page = target;
	}

	async function showPage(target: number) {
		busy = true;
		try {
			await feedback.run(() => load(target));
		} finally {
			busy = false;
		}
	}

	onMount(() => { void showPage(1); });

	async function act(row: SuggestionRemoval, action: RemovalDecision | 'restore') {
		busy = true;
		try {
			await feedback.run(async () => {
				try {
					if (action === 'restore') await api.restoreSuggestion(row.id);
					else await api.decideSuggestionRemoval(row.id, action);
				} catch (error) {
					if (error instanceof ApiError && error.status === 409) {
						inboxUpdates.revision++;
						await load(page);
					}
					throw error;
				}
				rows = rows?.filter((item) => item.id !== row.id) ?? [];
				inboxUpdates.revision++;
				onchange?.();
				await load(page);
			}, action === 'restore' ? `Restored ${row.title} to Suggestions.` : `Request ${action} for ${row.title}.`);
		} finally {
			busy = false;
		}
	}
</script>

<section class="card stack" aria-labelledby={headingId} aria-busy={busy}>
	<h2 id={headingId}>{heading}</h2>
	{#if rows === null}
		{#if busy}<p class="muted">Loading…</p>{:else}<button type="button" class="secondary" onclick={() => showPage(page)}>Retry</button>{/if}
	{:else if rows.length === 0}
		<p class="muted">{view === 'pending' ? 'No requests awaiting review.' : 'No movies removed from Suggestions.'}</p>
	{:else}
		<ul class="removals">
			{#each rows as row (row.id)}
				<li>
					<div class="stack removal-details">
						<strong><a href={`/title/movie/${row.tmdb_id}`}>{row.title}</a></strong>
						<p class="muted">Requested by {row.requested_by ?? 'a deleted member'} · <time datetime={row.created_at}>{dateTime(row.created_at)}</time></p>
						<p class="reason">{row.reason}</p>
						{#if row.reviewed_at}<p class="muted">Approved <time datetime={row.reviewed_at}>{dateTime(row.reviewed_at)}</time></p>{/if}
					</div>
					<div class="actions">
						{#if view === 'pending'}
							<button type="button" class="secondary" disabled={busy} aria-label={`Dismiss removal request for ${row.title}`} onclick={() => act(row, 'dismissed')}>Dismiss</button>
							<button type="button" disabled={busy} aria-label={`Approve removal from Suggestions for ${row.title}`} onclick={() => act(row, 'approved')}>Approve removal</button>
						{:else}
							<button type="button" class="secondary" disabled={busy} aria-label={`Restore ${row.title} to Suggestions`} onclick={() => act(row, 'restore')}>Restore to Suggestions</button>
						{/if}
					</div>
				</li>
			{/each}
		</ul>
	{/if}
	{#if pages > 1}
		<nav class="actions" aria-label={`${heading} pages`}>
			<button type="button" class="secondary" disabled={busy || page <= 1} onclick={() => showPage(page - 1)}>Previous</button>
			<span class="muted">Page {page} of {pages}</span>
			<button type="button" class="secondary" disabled={busy || page >= pages} onclick={() => showPage(page + 1)}>Next</button>
		</nav>
	{/if}
	<FeedbackLine {feedback} />
</section>

<style>
	@layer components {
		.removals {
			list-style: none;
			margin: 0;
			padding: 0;
		}
		.removals li {
			display: flex;
			flex-wrap: wrap;
			justify-content: space-between;
			gap: 1rem;
			padding-block: 0.85rem;
			border-top: 1px solid var(--border);
		}
		.removal-details {
			gap: 0.3rem;
			min-width: 0;
			overflow-wrap: anywhere;
		}
		.removal-details p {
			margin: 0;
		}
		.reason {
			white-space: pre-wrap;
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: 0.5rem;
		}
	}
</style>
