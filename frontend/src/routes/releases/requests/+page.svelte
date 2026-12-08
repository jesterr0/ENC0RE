<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Review of tracker requests the matcher could not place (docs/scope/request-sources.md,
	// decision 5): a manager sets the title (and season) or dismisses the request. A
	// dismissed request stays hidden until the tracker changes it.
	import { api, type RequestPage, type TrackerRequest } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import Modal from '#lib/components/Modal.svelte';
	import Select from '#lib/components/Select.svelte';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { reward } from '#lib/requests.ts';
	import { session } from '#lib/session.svelte.ts';

	let result = $state<RequestPage | null>(null);
	let pageNumber = $state(1);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);

	let dialogOpen = $state(false);
	let action = $state<{ kind: 'title' | 'dismiss'; request: TrackerRequest } | null>(null);
	let reason = $state('');
	let mediaType = $state<'movie' | 'tv'>('movie');
	let tmdbId = $state('');
	let season = $state('');
	let busy = $state(false);
	let formError = $state<string | null>(null);

	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / 25)) : 1);

	async function reload() {
		try {
			result = await api.requestReview(pageNumber);
			error = null;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	function open(kind: 'title' | 'dismiss', request: TrackerRequest) {
		action = { kind, request };
		reason = '';
		tmdbId = '';
		season = '';
		mediaType = 'movie';
		formError = null;
		dialogOpen = true;
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!action) return;
		const { kind, request } = action;
		busy = true;
		formError = null;
		try {
			if (kind === 'title') {
				await api.setRequestTitle(request.id, {
					media_type: mediaType,
					tmdb_id: Number(tmdbId),
					season_number: mediaType === 'tv' && season !== '' ? Number(season) : null
				});
				notice = 'Title set. The worker matches the request shortly.';
			} else {
				await api.dismissRequest(request.id, reason.trim());
				notice = 'Request dismissed.';
			}
			dialogOpen = false;
			await reload();
		} catch (e) {
			formError = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />
	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		<p class="muted">
			Requests the matcher couldn't place. <strong>Set title</strong> tells it which title (and season) the
			request is for; <strong>Dismiss</strong> hides it until the tracker changes it.
		</p>
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if notice}<p class="ok" role="status">{notice}</p>{/if}

		{#if result}
			<p class="muted" aria-live="polite">{result.total} to review</p>
			<ul class="list">
				{#each result.items as r (r.id)}
					{@const bounty = reward(r.reward_amount, r.reward_unit)}
					<li class="card stack">
						<div class="head">
							<span class="name">{r.name}</span>
							<span class="badge">{r.match_reason ?? 'unresolved'}</span>
						</div>
						{#if r.message}<p class="reason">{r.message}</p>{/if}
						<dl class="facts">
							<dt>Source</dt>
							<dd>
								{r.source_label}
								{#if r.url}
									· <a href={r.url} rel="noopener noreferrer" target="_blank"
										>open on the tracker<span class="visually-hidden"> (opens the tracker)</span></a
									>
								{/if}
							</dd>
							<dt>Asked</dt>
							<dd><Hint text={dateTime(r.requested_at)}><time datetime={r.requested_at}>{ago(r.requested_at)}</time></Hint></dd>
							{#if bounty}<dt>Reward</dt><dd>{bounty}</dd>{/if}
						</dl>
						<div class="actions">
							<button type="button" onclick={() => open('title', r)}>Set title…</button>
							<button type="button" class="secondary" onclick={() => open('dismiss', r)}>Dismiss…</button>
						</div>
					</li>
				{:else}
					<li class="muted">Nothing to review.</li>
				{/each}
			</ul>
			{#if totalPages > 1}
				<nav class="pager" aria-label="Pagination">
					<button class="secondary" disabled={pageNumber <= 1} onclick={() => { pageNumber--; reload(); }}>Previous</button>
					<span>Page {pageNumber} of {totalPages}</span>
					<button class="secondary" disabled={pageNumber >= totalPages} onclick={() => { pageNumber++; reload(); }}>Next</button>
				</nav>
			{/if}
		{/if}
	{/if}
</main>

<Modal bind:open={dialogOpen} dismissable={false} onclosed={() => (action = null)}
	title={action?.kind === 'title' ? 'Set the title' : 'Dismiss this request?'}>
	{#if action}
		<p><span class="name">{action.request.name}</span></p>
		<form class="stack" onsubmit={submit}>
			{#if action.kind === 'title'}
				<div class="field">
					<label for="req-type">Type</label>
					<Select id="req-type" value={mediaType} onchange={(v) => (mediaType = v as 'movie' | 'tv')}
						options={[
							{ value: 'movie', label: 'Movie' },
							{ value: 'tv', label: 'TV series' }
						]} />
				</div>
				<div class="field">
					<label for="req-tmdb">TMDb ID</label>
					<input id="req-tmdb" type="number" inputmode="numeric" min="1" required bind:value={tmdbId} />
				</div>
				{#if mediaType === 'tv'}
					<div class="field">
						<label for="req-season">Season (leave empty if the request's name says it)</label>
						<input id="req-season" type="number" inputmode="numeric" min="0" bind:value={season} />
					</div>
				{/if}
				<p class="muted">The answer stays with the request when the tracker changes it.</p>
			{:else}
				<div class="field">
					<label for="req-reason">Reason (optional)</label>
					<textarea id="req-reason" bind:value={reason} maxlength="500" rows="3"></textarea>
				</div>
				<p class="muted">It leaves the review list and the Requests page until the tracker changes it.</p>
			{/if}
			{#if formError}<p class="error" role="alert">{formError}</p>{/if}
			<div class="actions">
				<button type="button" class="secondary" data-autofocus onclick={() => (dialogOpen = false)}>Cancel</button>
				<button type="submit" disabled={busy || (action.kind === 'title' && !tmdbId)}>
					{action.kind === 'title' ? 'Set title' : 'Dismiss'}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	@layer components {
		.list {
			display: grid;
			gap: 0.75rem;
			margin: 1rem 0;
			padding: 0;
			list-style: none;
		}
		.head {
			display: flex;
			justify-content: space-between;
			align-items: start;
			gap: 0.75rem;
		}
		.name {
			overflow-wrap: anywhere;
			font-weight: 600;
		}
		.reason {
			margin: 0;
		}
		.facts {
			display: grid;
			grid-template-columns: max-content 1fr;
			gap: 0.2rem 0.9rem;
			margin: 0;
			font-size: var(--text-sm);
		}
		.facts dt {
			color: var(--muted);
		}
		.facts dd {
			margin: 0;
			overflow-wrap: anywhere;
		}
		.actions {
			display: flex;
			gap: 0.5rem;
			flex-wrap: wrap;
		}
		.badge {
			font-size: var(--text-xs);
			padding: 0.05rem 0.5rem;
			border: 1px solid var(--danger);
			color: var(--danger);
			border-radius: 999px;
			white-space: nowrap;
		}
		.pager {
			display: flex;
			gap: 0.75rem;
			align-items: center;
			justify-content: center;
		}
	}
</style>
