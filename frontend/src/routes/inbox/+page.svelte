<script lang="ts">
	import { dateTime } from '#lib/format.ts';
	import { page } from '$app/state';
	import { api, type InboxNotice } from '#lib/api.ts';
	import Pager from '#lib/Pager.svelte';
	import SuggestionRemovalList from '#lib/SuggestionRemovalList.svelte';
	import { inboxUpdates } from '#lib/inbox.svelte.ts';
	import { isStaff } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	// Notices about active claims link back to My claims.
	const CLAIM_LINKS = new Set([
		'claims.expiring',
		'claims.extended',
		'claims.edited',
		'claims.completion_declined'
	]);

	const PAGE_SIZE = 25;
	const pageNumber = $derived(
		Math.min(100_000, Math.max(1, parseInt(page.url.searchParams.get('page') ?? '1', 10) || 1))
	);
	let result = $state<{ total: number; items: InboxNotice[] } | null>(null);
	let error = $state<string | null>(null);
	let actionError = $state<string | null>(null);
	let reading = $state<number | null>(null);
	let reload = $state(0);

	$effect(() => {
		if (!session.info?.user) return;
		void reload;
		const controller = new AbortController();
		result = null;
		error = null;
		api.inbox(pageNumber, PAGE_SIZE, controller.signal).then(
			(value) => {
				if (!controller.signal.aborted) result = value;
			},
			(e) => {
				if (!controller.signal.aborted) error = e.message;
			}
		);
		return () => controller.abort();
	});

	async function markRead(id: number) {
		reading = id;
		actionError = null;
		try {
			const notice = await api.markNoticeRead(id);
			const row = result?.items.find((item) => item.id === id);
			if (row) row.read_at = notice.read_at;
			inboxUpdates.revision++;
		} catch (e) {
			actionError = (e as Error).message;
		} finally {
			reading = null;
		}
	}
</script>

{#if session.info?.user}
	<main class="stack">
		<h1>Inbox</h1>
		{#if isStaff(session.info.user.role)}<SuggestionRemovalList view="pending" onchange={() => reload++} />{/if}
		<section class="card stack" aria-labelledby="notices-heading">
			<h2 id="notices-heading">Your notices</h2>
			{#if error}
				<p class="error" role="alert">{error}</p>
				<button type="button" class="secondary" onclick={() => reload++}>Retry</button>
			{:else if result === null}
				<p class="muted">Loading…</p>
			{:else}
				{#if result.items.length === 0}
					<p class="muted">{result.total ? 'No notices on this page.' : 'No notices yet.'}</p>
				{:else}
					<ul class="notices">
						{#each result.items as item (item.id)}
							<li>
								<div class="stack notice">
									<h3>{item.title}</h3>
									<p>{item.message}</p>
									{#if CLAIM_LINKS.has(item.kind)}<p><a href="/claims">Go to My claims</a></p>{/if}
									<p class="muted"><time datetime={item.created_at}>{dateTime(item.created_at)}</time>{#if !item.read_at} · Unread{/if}</p>
								</div>
								{#if !item.read_at}
									<button type="button" class="secondary" disabled={reading !== null} onclick={() => markRead(item.id)}>Mark as read</button>
								{/if}
							</li>
						{/each}
					</ul>
				{/if}
				<Pager page={pageNumber} pages={Math.ceil(result.total / PAGE_SIZE)} href={(n) => `?page=${n}`} label="Notice pages" />
			{/if}
			{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
		</section>
	</main>
{/if}

<style>
	@layer components {
		.notices {
			list-style: none;
			margin: 0;
			padding: 0;
		}
		.notices li {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			justify-content: space-between;
			gap: 1rem;
			padding-block: 0.85rem;
			border-top: 1px solid var(--border);
		}
		.notice {
			gap: 0.3rem;
			min-width: 0;
			overflow-wrap: anywhere;
		}
		.notice h3, .notice p {
			margin: 0;
		}
	}
</style>
