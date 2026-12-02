<script lang="ts">
	// Operator review: sightings the matcher could not settle on its own.
	import {
		api,
		type ReleaseSource,
		type Sighting,
		type SightingPage,
		type SightingStatus
	} from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import { page } from '$app/state';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	const STATUSES: { value: SightingStatus | 'all'; label: string }[] = [
		{ value: 'unresolved', label: 'Needs review' },
		{ value: 'pending', label: 'Waiting for the worker' },
		{ value: 'matched', label: 'Matched' },
		{ value: 'ignored', label: 'Ignored' },
		{ value: 'dismissed', label: 'Dismissed' },
		{ value: 'all', label: 'All' }
	];
	const PAGE_SIZE = 25;

	let status = $state<SightingStatus | 'all'>('unresolved');
	// The Sources page links here with ?source=<id>.
	let sourceId = $state(page.url.searchParams.get('source') ?? '');
	let query = $state('');
	let pageNumber = $state(1);
	let result = $state<SightingPage | null>(null);
	let sources = $state<ReleaseSource[]>([]);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);

	// The action dialog: complete the candidate claim, or dismiss the sighting.
	let dialog: HTMLDialogElement;
	let action = $state<{ kind: 'complete' | 'dismiss'; sighting: Sighting } | null>(null);
	let reason = $state('');
	let busy = $state(false);

	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);

	async function reload() {
		const q = new URLSearchParams({
			status,
			page: String(pageNumber),
			page_size: String(PAGE_SIZE)
		});
		if (sourceId) q.set('source_id', sourceId);
		if (query.trim()) q.set('q', query.trim());
		try {
			result = await api.sightings(q);
			error = null;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
		api.sources().then((s) => (sources = s)).catch(() => {});
	});

	function filter(event: SubmitEvent) {
		event.preventDefault();
		pageNumber = 1;
		reload();
	}

	function gotoPage(n: number) {
		pageNumber = n;
		reload();
	}

	async function act(fn: () => Promise<unknown>, message: string) {
		error = null;
		notice = null;
		try {
			await fn();
			notice = message;
			await reload();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function rematch(s: Sighting) {
		act(() => api.rematchSighting(s.id), 'Queued for matching. The worker picks it up shortly.');
	}

	function openAction(kind: 'complete' | 'dismiss', sighting: Sighting) {
		action = { kind, sighting };
		reason = '';
		dialog.showModal();
	}

	async function submitAction(event: SubmitEvent) {
		event.preventDefault();
		if (!action) return;
		const { kind, sighting } = action;
		busy = true;
		try {
			if (kind === 'complete' && sighting.claim) {
				await act(
					() => api.completeClaim(sighting.claim!.id, reason.trim(), sighting.id),
					`Claim on ${sighting.claim.title} completed.`
				);
			} else {
				await act(() => api.dismissSighting(sighting.id, reason.trim()), 'Sighting dismissed.');
			}
			dialog.close();
		} finally {
			busy = false;
		}
	}

	function scopeText(s: Sighting) {
		const p = s.parsed;
		if (!p) return null;
		const parts: string[] = [];
		if (p.scope === 'season') parts.push(`Season ${p.season}`);
		else if (p.scope === 'episode') parts.push(p.season !== null ? `S${p.season}E${p.episode}` : 'Episode');
		else if (p.scope) parts.push(p.scope.replace('_', ' '));
		for (const [key, values] of Object.entries(p.attributes)) parts.push(`${key}: ${values.join(' or ')}`);
		if (p.group) parts.push(`group ${p.group}`);
		return parts.join(' · ');
	}

	function ids(s: Sighting) {
		const out: string[] = [];
		if (s.external_ids.tmdb) out.push(`TMDb ${s.external_ids.tmdb.media_type}/${s.external_ids.tmdb.id}`);
		if (s.external_ids.imdb) out.push(`IMDb ${s.external_ids.imdb}`);
		if (s.external_ids.tvdb) out.push(`TVDB ${s.external_ids.tvdb}`);
		return out.join(' · ') || 'No external IDs';
	}
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	{#if session.info?.user?.role !== 'manager'}
		<p class="error">Managers only.</p>
	{:else}
		<form class="filters" onsubmit={filter} role="search" aria-label="Filter sightings">
			<div class="field">
				<label for="status">Show</label>
				<select id="status" bind:value={status} onchange={() => { pageNumber = 1; reload(); }}>
					{#each STATUSES as s (s.value)}<option value={s.value}>{s.label}</option>{/each}
				</select>
			</div>
			<div class="field">
				<label for="source">Source</label>
				<select id="source" bind:value={sourceId} onchange={() => { pageNumber = 1; reload(); }}>
					<option value="">Any</option>
					{#each sources as s (s.id)}<option value={String(s.id)}>{s.label}</option>{/each}
				</select>
			</div>
			<div class="field grow">
				<label for="q">Release name contains</label>
				<input id="q" type="search" bind:value={query} maxlength="100" autocomplete="off" />
			</div>
			<button type="submit">Filter</button>
		</form>

		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if notice}<p class="ok" role="status">{notice}</p>{/if}

		{#if result}
			<p class="muted">
				{result.total.toLocaleString()} sighting{result.total === 1 ? '' : 's'}
				{#if status !== 'unresolved' && result.unresolved}
					· <button class="link" onclick={() => { status = 'unresolved'; pageNumber = 1; reload(); }}>
						{result.unresolved} need review
					</button>
				{/if}
			</p>
			<ul class="list">
				{#each result.items as s (s.id)}
					<li class="card stack">
						<div class="head">
							<code class="name">{s.raw_name}</code>
							<span class="badge status-{s.status}">{s.status}</span>
						</div>
						{#if s.message}
							<p class="reason">
								<strong>{s.message}</strong>
								{#if s.detail}<span>{s.detail}</span>{/if}
							</p>
						{/if}
						{#if s.last_error}<p class="error small">Last error: {s.last_error}</p>{/if}
						<dl class="facts">
							<dt>Source</dt>
							<dd>
								{s.source_label}{#if !s.trusted} <span class="muted">(not trusted)</span>{/if}
								· item
								{#if s.url}
									<a href={s.url} rel="noopener noreferrer" target="_blank">{s.source_item_id}</a>
								{:else}
									{s.source_item_id}
								{/if}
							</dd>
							<dt>Published</dt>
							<dd title={dateTime(s.published_at)}>{ago(s.published_at)}</dd>
							<dt>Identity</dt>
							<dd>{ids(s)}</dd>
							{#if scopeText(s)}
								<dt>Read as</dt>
								<dd>{scopeText(s)}</dd>
							{/if}
							{#if s.claim}
								<dt>Claim</dt>
								<dd>
									{s.claim.title}{#if s.claim.season_number !== null}, season {s.claim.season_number}{/if}
									· {s.claim.member} · {s.claim.state}
								</dd>
							{/if}
						</dl>
						<div class="actions">
							{#if s.claim?.state === 'active' && s.reason !== 'completed'}
								<button onclick={() => openAction('complete', s)}>Complete claim…</button>
							{/if}
							{#if s.reason !== 'completed' && s.status !== 'pending'}
								<button class="secondary" onclick={() => rematch(s)}>Match again</button>
							{/if}
							{#if s.reason !== 'completed' && s.status !== 'dismissed'}
								<button class="secondary" onclick={() => openAction('dismiss', s)}>Dismiss…</button>
							{/if}
						</div>
					</li>
				{:else}
					<li class="muted">
						{status === 'unresolved' ? 'Nothing needs review.' : 'No sightings match.'}
					</li>
				{/each}
			</ul>
			{#if totalPages > 1}
				<nav class="pager" aria-label="Pagination">
					<button class="secondary" disabled={pageNumber <= 1} onclick={() => gotoPage(pageNumber - 1)}>Previous</button>
					<span>Page {result.page} of {totalPages}</span>
					<button class="secondary" disabled={pageNumber >= totalPages} onclick={() => gotoPage(pageNumber + 1)}>Next</button>
				</nav>
			{/if}
		{/if}
	{/if}
</main>

<dialog bind:this={dialog} aria-labelledby="action-title" onclose={() => (action = null)}>
	{#if action}
		<h1 id="action-title">
			{action.kind === 'complete' ? 'Complete this claim?' : 'Dismiss this sighting?'}
		</h1>
		<p><code class="name">{action.sighting.raw_name}</code></p>
		{#if action.kind === 'complete' && action.sighting.claim}
			<p>
				Marks {action.sighting.claim.member}'s claim on {action.sighting.claim.title} as completed by
				this release. This can't be undone.
			</p>
		{:else}
			<p class="muted">It leaves the review list. Nothing else changes; you can match it again later.</p>
		{/if}
		<form class="stack" onsubmit={submitAction}>
			<div class="field">
				<label for="action-reason">
					Reason{action.kind === 'dismiss' ? ' (optional)' : ''}
				</label>
				<textarea id="action-reason" bind:value={reason} maxlength="500" rows="3"
					required={action.kind === 'complete'}></textarea>
			</div>
			<div class="actions">
				<!-- The dialog guide puts initial focus on the safe action of an irreversible confirm. -->
				<!-- svelte-ignore a11y_autofocus -->
				<button type="button" class="secondary" autofocus onclick={() => dialog.close()}>Cancel</button>
				<button type="submit" disabled={busy || (action.kind === 'complete' && !reason.trim())}>
					{action.kind === 'complete' ? 'Complete claim' : 'Dismiss'}
				</button>
			</div>
		</form>
	{/if}
</dialog>

<style>
	main {
		max-width: 72rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 3rem;
		display: grid;
		gap: 1rem;
	}
	h1 {
		margin-block-end: 0;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 0.9rem;
		align-items: end;
	}
	.grow {
		flex: 1;
		min-width: 14rem;
	}
	.list {
		list-style: none;
		padding: 0;
		margin: 0;
		display: grid;
		gap: 0.75rem;
	}
	.head {
		display: flex;
		justify-content: space-between;
		align-items: start;
		gap: 0.75rem;
	}
	.name {
		font-size: 0.95rem;
		overflow-wrap: anywhere;
	}
	.reason {
		margin: 0;
		display: grid;
		gap: 0.15rem;
	}
	.facts {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.2rem 0.9rem;
		margin: 0;
		font-size: 0.92rem;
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
		font-size: 0.8rem;
		padding: 0.05rem 0.5rem;
		border: 1px solid var(--border);
		border-radius: 999px;
		white-space: nowrap;
	}
	.status-unresolved {
		border-color: var(--danger);
		color: var(--danger);
	}
	.status-matched {
		border-color: var(--accent);
	}
	.small {
		font-size: 0.88rem;
		margin: 0;
	}
	.ok {
		color: var(--accent);
	}
	button.link {
		background: none;
		border: 0;
		padding: 0;
		color: var(--accent);
		text-decoration: underline;
		cursor: pointer;
	}
	.pager {
		display: flex;
		gap: 0.75rem;
		align-items: center;
		justify-content: center;
	}
	dialog {
		max-inline-size: min(36rem, 92vw);
	}
	dialog h1 {
		font-size: 1.25rem;
		margin-block-start: 0;
	}
	textarea {
		font: inherit;
		padding: 0.45rem 0.6rem;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--input);
		color: var(--text);
	}
	@media (width < 520px) {
		.facts {
			grid-template-columns: 1fr;
		}
	}
</style>
