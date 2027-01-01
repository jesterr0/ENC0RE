<script lang="ts">
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Operator review: sightings the matcher could not settle on its own.
	import {
		api,
		type ClaimCompletionRequest,
		type Qualifier,
		type SightingResolution,
		type Variant,
		type ReleaseSource,
		type Sighting,
		type SightingBulk,
		type SightingPage,
		type SightingStatus
	} from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import { page } from '$app/state';
	import { refreshAttention } from '#lib/attention.svelte.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';
	import Modal from '#lib/components/Modal.svelte';
	import Select from '#lib/components/Select.svelte';
	import MemberName from '#lib/MemberName.svelte';

	const STATUSES: { value: SightingStatus | 'all'; label: string }[] = [
		{ value: 'unresolved', label: 'Needs review' },
		{ value: 'pending', label: 'Waiting for the worker' },
		{ value: 'matched', label: 'Matched' },
		{ value: 'ignored', label: 'Ignored' },
		{ value: 'dismissed', label: 'Dismissed' },
		{ value: 'all', label: 'All' }
	];
	const PAGE_SIZE = 25;
	const MODE_NOTE = { trusted: 'trusted', review: 'review mode', observe: 'observe only' } as const;

	// The Sources page links here with ?source=<id> (and ?status=ignored).
	const linkedStatus = page.url.searchParams.get('status');
	let status = $state<SightingStatus | 'all'>(
		STATUSES.some((s) => s.value === linkedStatus) ? (linkedStatus as SightingStatus | 'all') : 'unresolved'
	);
	let sourceId = $state(page.url.searchParams.get('source') ?? '');
	let query = $state('');
	let reasonFilter = $state('');
	// The filters the list shows: what a bulk action acts on (not unsubmitted edits).
	let applied = $state<Omit<SightingBulk, 'action'> | null>(null);
	let pageNumber = $state(1);
	let result = $state<SightingPage | null>(null);
	let managerCanComplete = $state(false);
	const canComplete = $derived(isAdmin(session.info?.user?.role) || managerCanComplete);
	let completionRequests = $state<ClaimCompletionRequest[] | null>(null);
	let requestError = $state<string | null>(null);
	let requestNotice = $state<string | null>(null);
	let decisionOpen = $state(false);
	let decision = $state<{ item: ClaimCompletionRequest; kind: 'approve' | 'decline' } | null>(null);
	let decisionError = $state<string | null>(null);
	let decisionBusy = $state(false);
	let sources = $state<ReleaseSource[]>([]);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);

	// The action dialog: complete the candidate claim, or dismiss the sighting.
	let dialogOpen = $state(false);
	let action = $state<{ kind: 'complete' | 'dismiss'; sighting: Sighting } | null>(null);
	let reason = $state('');
	let busy = $state(false);

	// The resolve dialog: say what a release is (variant, title, season).
	const VARIANT_REASONS = new Set(['ambiguous_variant', 'missing_evidence', 'variant_not_claimable', 'stale_resolution']);
	const TITLE_REASONS = new Set(['no_external_ids', 'unknown_title', 'conflicting_ids']);
	const SCOPE_REASONS = new Set(['unknown_scope', 'scope_conflict']);
	// Observe-only sources never complete claims, so their sightings aren't resolved.
	const resolvable = (s: Sighting) =>
		(s.status === 'unresolved' || s.status === 'ignored') &&
		s.source_mode !== 'observe' &&
		!!s.reason &&
		[VARIANT_REASONS, TITLE_REASONS, SCOPE_REASONS].some((set) => set.has(s.reason!));
	let resolveOpen = $state(false);
	let resolving = $state<Sighting | null>(null);
	let variants = $state<Variant[]>([]);
	let qualifierDefs = $state<Qualifier[]>([]);
	let pickedVariant = $state('');
	let pickedQualifiers = $state<Record<string, string>>({});
	let titleType = $state<'movie' | 'tv'>('movie');
	// Number inputs: bind:value gives a number, or null when emptied.
	let titleId = $state<number | null>(null);
	let season = $state<number | null>(null);
	let resolveError = $state<string | null>(null);

	const needsVariant = $derived(!!resolving?.reason && VARIANT_REASONS.has(resolving.reason));
	const needsTitle = $derived(!!resolving?.reason && TITLE_REASONS.has(resolving.reason));
	const needsSeason = $derived(!!resolving?.reason && SCOPE_REASONS.has(resolving.reason));

	const assignment = (key: string) =>
		Object.fromEntries(key.split('|').map((pair) => pair.split('=') as [string, string]));

	/** Whether a variant agrees with what matching read from the release. */
	function fits(s: Sighting, v: Variant) {
		const read = s.parsed?.attributes ?? {};
		return Object.entries(assignment(v.key)).every(([k, value]) => !read[k] || read[k].includes(value));
	}

	const variantChoices = $derived.by(() => {
		const s = resolving;
		if (!s) return [];
		return [...variants]
			.map((v) => ({ ...v, fits: fits(s, v) }))
			.sort((a, b) => Number(b.fits) - Number(a.fits));
	});

	async function openResolve(s: Sighting) {
		resolving = s;
		resolveError = null;
		const read = s.parsed?.attributes ?? {};
		try {
			[variants, qualifierDefs] = await Promise.all([api.variants(), api.qualifiers()]);
		} catch (e) {
			error = (e as Error).message;
			return;
		}
		const fitting = variants.filter((v) => fits(s, v));
		pickedVariant = VARIANT_REASONS.has(s.reason ?? '') && fitting.length === 1 ? fitting[0].key : '';
		pickedQualifiers = Object.fromEntries(
			qualifierDefs.map((q) => {
				// Only a value the list has: an unknown one (sent by an adapter) can't be picked.
				const values = (read[q.key] ?? []).filter((v) => q.values.some((x) => x.key === v));
				return [q.key, values.length === 1 ? values[0] : ''];
			})
		);
		const known = s.resolved?.title ?? (s.external_ids.tmdb && { media_type: s.external_ids.tmdb.media_type, tmdb_id: s.external_ids.tmdb.id });
		titleType = known ? known.media_type : 'movie';
		titleId = known ? known.tmdb_id : null;
		season = s.resolved?.season ?? s.parsed?.season ?? null;
		resolveOpen = true;
	}

	/** What the dialog says, leaving out what matches how the sighting already reads. */
	function resolution(s: Sighting): SightingResolution {
		const out: SightingResolution = {};
		if (pickedVariant) {
			const attributes: Record<string, string | null> = { ...assignment(pickedVariant) };
			for (const q of qualifierDefs) attributes[q.key] = pickedQualifiers[q.key] || null;
			out.attributes = attributes;
		}
		const ids = s.external_ids.tmdb;
		// A movie title also settles the scope (a movie whose name says a season).
		const movieScope = needsSeason && titleType === 'movie';
		const changed = !ids || ids.media_type !== titleType || ids.id !== titleId;
		if (titleId != null && (needsTitle || movieScope || changed))
			out.title = { media_type: titleType, tmdb_id: titleId };
		if (titleType === 'tv' && season != null && (needsSeason || season !== s.parsed?.season))
			out.season = season;
		return out;
	}

	const canResolve = $derived.by(() => {
		if (!resolving) return false;
		if (needsVariant && !pickedVariant) return false;
		if (needsTitle && titleId == null) return false;
		return Object.keys(resolution(resolving)).length > 0;
	});

	async function submitResolve(event: SubmitEvent) {
		event.preventDefault();
		const s = resolving;
		if (!s || !canResolve || busy) return;
		busy = true;
		resolveError = null;
		try {
			const done = await api.resolveSighting(s.id, s.updated_at, resolution(s));
			notice =
				done.reason === 'completed'
					? 'Resolved. The claim is complete.'
					: done.status === 'matched'
						? 'Resolved. The release is recorded.'
						: `Resolved, but: ${done.message ?? done.reason}${done.detail ? ` ${done.detail}` : ''}`;
			resolveOpen = false;
			await Promise.all([reload(), canComplete ? reloadCompletionRequests() : null, refreshAttention()]);
		} catch (e) {
			resolveError = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function clearResolution(s: Sighting) {
		act(() => api.clearResolution(s.id, s.updated_at), 'Resolution cleared. The sighting was matched again as its source sent it.');
	}

	function resolvedText(s: Sighting) {
		const r = s.resolved;
		if (!r) return null;
		const parts: string[] = [];
		if (r.title) parts.push(`TMDb ${r.title.media_type}/${r.title.tmdb_id}`);
		if (r.season !== undefined) parts.push(`season ${r.season}`);
		for (const [k, v] of Object.entries(r.attributes ?? {})) parts.push(`${k}: ${v ?? 'none'}`);
		return parts.join(' · ');
	}

	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);

	async function reload() {
		const q = new URLSearchParams({
			status,
			page: String(pageNumber),
			page_size: String(PAGE_SIZE)
		});
		if (sourceId) q.set('source_id', sourceId);
		if (query.trim()) q.set('q', query.trim());
		if (reasonFilter) q.set('reason', reasonFilter);
		const filters = {
			status,
			source_id: sourceId ? Number(sourceId) : null,
			q: query.trim() || null,
			reason: reasonFilter || null
		};
		try {
			result = await api.sightings(q);
			applied = filters;
			error = null;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
		api.sources().then((s) => (sources = s)).catch(() => {});
	});

	$effect(() => {
		api.group().then((g) => (managerCanComplete = g.manual_completion_role === 'manager')).catch(() => {});
	});

	async function reloadCompletionRequests() {
		requestError = null;
		try {
			completionRequests = await api.completionRequests();
		} catch (e) {
			requestError = (e as Error).message;
		}
	}

	$effect(() => {
		if (canComplete) reloadCompletionRequests();
	});

	function openDecision(item: ClaimCompletionRequest, kind: 'approve' | 'decline') {
		decision = { item, kind };
		decisionError = null;
		decisionOpen = true;
	}

	async function submitDecision(event: SubmitEvent) {
		event.preventDefault();
		if (!decision || decisionBusy) return;
		const { item, kind } = decision;
		const form = new FormData(event.currentTarget as HTMLFormElement);
		decisionBusy = true;
		decisionError = requestNotice = null;
		try {
			await api.reviewCompletionRequest(item, kind, String(form.get('reason') ?? '').trim());
			requestNotice = kind === 'approve' ? `Claim on ${item.title} completed.` : 'Completion request declined.';
			decisionOpen = false;
			await Promise.all([reloadCompletionRequests(), reload(), refreshAttention()]);
		} catch (e) {
			decisionError = (e as Error).message;
			await reloadCompletionRequests();
		} finally {
			decisionBusy = false;
		}
	}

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
			await Promise.all([reload(), canComplete ? reloadCompletionRequests() : null, refreshAttention()]);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function rematch(s: Sighting) {
		act(() => api.rematchSighting(s.id), 'Queued for matching. The worker picks it up shortly.');
	}

	function confirm(s: Sighting) {
		act(async () => {
			const done = await api.confirmSighting(s.id, s.updated_at);
			if (done.reason === 'completed') return;
			if (done.status !== 'matched') throw new Error(`Confirmed, but: ${done.message ?? done.reason}`);
		}, s.claim?.state === 'active' ? 'Confirmed. The claim is complete.' : 'Confirmed. The release is recorded.');
	}

	function openAction(kind: 'complete' | 'dismiss', sighting: Sighting) {
		action = { kind, sighting };
		reason = '';
		dialogOpen = true;
	}

	async function submitAction(event: SubmitEvent) {
		event.preventDefault();
		if (!action) return;
		const { kind, sighting } = action;
		busy = true;
		try {
			if (kind === 'complete' && sighting.claim) {
				await act(
					() => api.completeClaim(sighting.claim!.id, reason.trim(), sighting),
					`Claim on ${sighting.claim.title} completed.`
				);
			} else {
				await act(() => api.dismissSighting(sighting.id, reason.trim()), 'Sighting dismissed.');
			}
			dialogOpen = false;
		} finally {
			busy = false;
		}
	}

	// Act on all: one action on every sighting the applied filters select.
	type BulkAction = SightingBulk['action'];
	const BULK_ACTIONS: { value: BulkAction; label: string }[] = [
		{ value: 'dismiss', label: 'Dismiss all' },
		{ value: 'rematch', label: 'Match all again' },
		{ value: 'resolve', label: 'Resolve all to a variant' }
	];
	let bulkOpen = $state(false);
	let bulkAction = $state<BulkAction>('dismiss');
	let bulkNote = $state('');
	let bulkVariant = $state('');
	let bulkQualifiers = $state<Record<string, string>>({});
	// How many the action touches now (a dry run); null while unknown.
	let bulkCount = $state<number | null>(null);
	let bulkError = $state<string | null>(null);
	let bulkBusy = $state(false);

	function bulkBody(): SightingBulk | null {
		if (!applied) return null;
		const body: SightingBulk = { ...applied, action: bulkAction };
		if (bulkAction === 'dismiss') body.note = bulkNote.trim() || null;
		if (bulkAction === 'resolve') {
			if (!bulkVariant) return null;
			// Only the qualifiers picked; the others stay as each name says.
			const picked = Object.entries(bulkQualifiers).filter(([, v]) => v);
			body.attributes = { ...assignment(bulkVariant), ...Object.fromEntries(picked) };
		}
		return body;
	}

	async function previewBulk() {
		bulkCount = null;
		bulkError = null;
		const body = bulkBody();
		if (!body) return;
		try {
			bulkCount = (await api.previewSightingBulk(body)).count;
		} catch (e) {
			bulkError = (e as Error).message;
		}
	}

	async function openBulk() {
		bulkAction = 'dismiss';
		bulkNote = '';
		bulkVariant = '';
		bulkQualifiers = {};
		bulkOpen = true;
		if (!variants.length) {
			try {
				[variants, qualifierDefs] = await Promise.all([api.variants(), api.qualifiers()]);
			} catch (e) {
				bulkError = (e as Error).message;
			}
		}
		await previewBulk();
	}

	async function submitBulk(event: SubmitEvent) {
		event.preventDefault();
		const body = bulkBody();
		if (!body || bulkCount === null || bulkBusy) return;
		bulkBusy = true;
		bulkError = null;
		try {
			const { count } = await api.sightingBulk(body, bulkCount);
			const n = `${count.toLocaleString()} sighting${count === 1 ? '' : 's'}`;
			notice =
				bulkAction === 'dismiss'
					? `Dismissed ${n}.`
					: `Queued ${n} for matching. The worker works through them shortly.`;
			error = null;
			bulkOpen = false;
			await Promise.all([reload(), refreshAttention()]);
		} catch (e) {
			bulkError = (e as Error).message;
			await previewBulk();
		} finally {
			bulkBusy = false;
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

	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		{#if canComplete}
			<section class="stack" aria-labelledby="completion-requests-heading">
				<h2 id="completion-requests-heading">Claim completion requests</h2>
				{#if requestError}<p class="error" role="alert">{requestError}</p>{/if}
				{#if requestNotice}<p class="ok" role="status">{requestNotice}</p>{/if}
				{#if completionRequests?.length}
					{#if completionRequests.length === 50}<p class="muted">Showing the oldest 50 pending requests.</p>{/if}
					<ul class="list">
						{#each completionRequests as item (item.claim_id)}
							<li class="card stack">
								<p>
									<strong>{item.title}</strong>
									· {item.season_number === null ? 'Movie' : `Season ${item.season_number}`}
									· {item.variant_label} · <MemberName name={item.member} />
								</p>
								<p class="request-reason">{item.reason}</p>
								{#if item.release_url}
									<p><a href={item.release_url} target="_blank" rel="noreferrer">Open release link</a></p>
								{/if}
								<div class="actions">
									<button type="button" onclick={() => openDecision(item, 'approve')}>Approve…</button>
									<button type="button" class="secondary" onclick={() => openDecision(item, 'decline')}>Decline…</button>
								</div>
							</li>
						{/each}
					</ul>
				{:else if !requestError}
					<p class="muted">{completionRequests ? 'No pending completion requests.' : 'Loading requests…'}</p>
				{/if}
			</section>
		{/if}
		<form class="filters" onsubmit={filter} role="search" aria-label="Filter sightings">
			<div class="field">
				<label for="status">Show</label>
				<Select id="status" bind:value={status} options={STATUSES} onchange={() => { pageNumber = 1; reload(); }} />
			</div>
			<div class="field">
				<label for="source">Source</label>
				<Select id="source" bind:value={sourceId} onchange={() => { pageNumber = 1; reload(); }} options={[
					{ value: '', label: 'Any' },
					...sources.map((s) => ({ value: String(s.id), label: s.label }))
				]} />
			</div>
			<div class="field">
				<label for="reason">Reason</label>
				<Select id="reason" bind:value={reasonFilter} onchange={() => { pageNumber = 1; reload(); }} options={[
					{ value: '', label: 'Any' },
					...(result?.reasons ?? []).map((r) => ({ value: r.code, label: `${r.label} (${r.count.toLocaleString()})` })),
					...(reasonFilter && !result?.reasons.some((r) => r.code === reasonFilter)
						? [{ value: reasonFilter, label: reasonFilter }]
						: [])
				]} />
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
				{#if result.total > 0}
					· <button class="link" onclick={openBulk}>Act on all {result.total.toLocaleString()}…</button>
				{/if}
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
							{#if s.withdrawn_at}
								<Hint text={`Withdrawn by its source ${dateTime(s.withdrawn_at)}`}><span class="badge">withdrawn</span></Hint>
							{/if}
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
								{s.source_label}{#if s.source_mode !== 'trusted'} <span class="muted">({MODE_NOTE[s.source_mode]})</span>{/if}
								{#if s.confirmed_by}
									<span class="muted">· confirmed by <MemberName name={s.confirmed_by} /></span>
								{/if}
								· item
								{#if s.url}
									<a href={s.url} rel="noopener noreferrer" target="_blank">{s.source_item_id}</a>
								{:else}
									{s.source_item_id}
								{/if}
							</dd>
							<dt>Published</dt>
							<dd><Hint text={dateTime(s.published_at)}>{ago(s.published_at)}</Hint></dd>
							<dt>Identity</dt>
							<dd>{ids(s)}</dd>
							{#if scopeText(s)}
								<dt>Read as</dt>
								<dd>{scopeText(s)}</dd>
							{/if}
							{#if resolvedText(s)}
								<dt>Resolved as</dt>
								<dd>
									{resolvedText(s)}
									{#if s.resolved_by}<span class="muted">· by <MemberName name={s.resolved_by} /></span>{/if}
								</dd>
							{/if}
							{#if s.claim}
								<dt>Claim</dt>
								<dd>
									{s.claim.title}{#if s.claim.season_number !== null}, season {s.claim.season_number}{/if}
									· <MemberName name={s.claim.member} /> · {s.claim.state}
								</dd>
							{/if}
						</dl>
						<div class="actions">
							{#if s.reason === 'untrusted_source' && s.status === 'unresolved'}
								<button onclick={() => confirm(s)}>
									{s.claim?.state === 'active' ? 'Confirm and complete claim' : 'Confirm release'}
								</button>
							{:else if canComplete && s.claim?.state === 'active' && s.reason !== 'completed'}
								<button onclick={() => openAction('complete', s)}>Complete claim…</button>
							{/if}
							{#if resolvable(s) && !s.withdrawn_at}
								<button onclick={() => openResolve(s)}>Resolve…</button>
							{/if}
							{#if s.resolved && s.reason !== 'completed' && !s.withdrawn_at}
								<button class="secondary" onclick={() => clearResolution(s)}>Clear resolution</button>
							{/if}
							{#if s.reason !== 'completed' && s.status !== 'pending' && !s.withdrawn_at}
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

<Modal bind:open={dialogOpen} dismissable={false} onclosed={() => (action = null)}
	title={action?.kind === 'complete' ? 'Complete this claim?' : 'Dismiss this sighting?'}>
	{#if action}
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
				<!-- Initial focus on the safe action of an irreversible confirm. -->
				<button type="button" class="secondary" data-autofocus onclick={() => (dialogOpen = false)}>Cancel</button>
				<button type="submit" disabled={busy || (action.kind === 'complete' && !reason.trim())}>
					{action.kind === 'complete' ? 'Complete claim' : 'Dismiss'}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<Modal bind:open={resolveOpen} onclosed={() => (resolving = null)} title="Resolve this release">
	{#if resolving}
		<form class="stack" onsubmit={submitResolve}>
			<p><code class="name">{resolving.raw_name}</code></p>
			<p class="muted">
				Say what the release is. It is matched again at once as if its source were trusted, and
				completes an active claim that fits. Your answer stays with the sighting until the source changes
				the item.
			</p>
			<fieldset class="choices">
				<legend>Title</legend>
				<div class="row">
					<div class="field">
						<label for="resolve-type">Type</label>
						<Select id="resolve-type" value={titleType} onchange={(v) => (titleType = v as 'movie' | 'tv')}
							options={[
								{ value: 'movie', label: 'Movie' },
								{ value: 'tv', label: 'TV series' }
							]} />
					</div>
					<div class="field">
						<label for="resolve-tmdb">TMDb ID</label>
						<input id="resolve-tmdb" type="number" inputmode="numeric" min="1" bind:value={titleId}
							required={needsTitle} />
					</div>
					{#if titleType === 'tv'}
						<div class="field">
							<label for="resolve-season">Season</label>
							<input id="resolve-season" type="number" inputmode="numeric" min="0" bind:value={season}
								required={needsSeason} />
						</div>
					{/if}
				</div>
			</fieldset>
			<fieldset class="choices variants">
				<legend>Variant</legend>
				{#if !needsVariant}
					<label class="choice">
						<input type="radio" name="variant" value="" bind:group={pickedVariant} />
						As the name reads
					</label>
				{/if}
				{#each variantChoices as v (v.key)}
					<label class="choice">
						<input type="radio" name="variant" value={v.key} bind:group={pickedVariant} />
						{v.label}
						{#if v.fits}<span class="muted small">· fits the name</span>{/if}
					</label>
				{/each}
			</fieldset>
			{#if pickedVariant}
				{#each qualifierDefs as q (q.key)}
					<div class="field">
						<label for={`resolve-${q.key}`}>{q.label}</label>
						<Select id={`resolve-${q.key}`} bind:value={pickedQualifiers[q.key]} options={[
							{ value: '', label: 'None' },
							...q.values.map((v) => ({ value: v.key, label: v.label }))
						]} />
					</div>
				{/each}
			{/if}
			{#if resolveError}<p class="error" role="alert">{resolveError}</p>{/if}
			<div class="actions">
				<button type="button" class="secondary" onclick={() => (resolveOpen = false)}>Cancel</button>
				<button type="submit" disabled={busy || !canResolve}>Resolve</button>
			</div>
		</form>
	{/if}
</Modal>

<Modal bind:open={decisionOpen} dismissable={false} onclosed={() => (decision = null)}
	title={decision?.kind === 'approve' ? 'Approve completion?' : 'Decline completion request?'}>
	{#if decision}
		<form class="stack" onsubmit={submitDecision}>
			<p><strong>{decision.item.title}</strong> · {decision.item.variant_label} · <MemberName name={decision.item.member} /></p>
			{#if decision.kind === 'approve'}
				<p>Approving marks this claim complete and records the member’s reason in claim history.</p>
			{:else}
				<div class="field">
					<label for="decline-reason">Reason (sent to the member)</label>
					<textarea id="decline-reason" name="reason" maxlength="500" rows="3" required></textarea>
				</div>
			{/if}
			{#if decisionError}<p class="error" role="alert">{decisionError}</p>{/if}
			<div class="actions">
				<button type="button" class="secondary" data-autofocus disabled={decisionBusy} onclick={() => (decisionOpen = false)}>Cancel</button>
				<button type="submit" disabled={decisionBusy}>{decision.kind === 'approve' ? 'Approve and complete' : 'Decline request'}</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	@layer components {
		.request-reason {
			white-space: pre-wrap;
			overflow-wrap: anywhere;
		}
		main {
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
			font-size: var(--text-sm);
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
			font-size: var(--text-sm);
			margin: 0;
		}
		button.link {
			background: none;
			border: 0;
			padding: 0;
			color: var(--accent);
			text-decoration: underline;
			cursor: pointer;
		}
		.choices {
			border: 1px solid var(--border);
			border-radius: 8px;
			padding: 0.5rem 0.9rem;
			display: grid;
			gap: 0.35rem;
		}
		.variants {
			max-height: 18rem;
			overflow-y: auto;
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
		}
		.choice {
			display: flex;
			gap: 0.5rem;
			align-items: center;
		}
		.pager {
			display: flex;
			gap: 0.75rem;
			align-items: center;
			justify-content: center;
		}
		@media (width < 520px) {
			.facts {
				grid-template-columns: 1fr;
			}
		}
	}
</style>

<Modal bind:open={bulkOpen} dismissable={false} title="Act on all of these sightings">
	<form class="stack" onsubmit={submitBulk}>
		<p class="muted">
			Every sighting the current filters select, not only this page. A sighting that completed a claim
			is never touched.
		</p>
		<div class="field">
			<label for="bulk-action">Action</label>
			<Select id="bulk-action" value={bulkAction} options={BULK_ACTIONS}
				onchange={(v) => { bulkAction = v as BulkAction; previewBulk(); }} />
		</div>
		{#if bulkAction === 'dismiss'}
			<div class="field">
				<label for="bulk-note">Note (optional)</label>
				<textarea id="bulk-note" bind:value={bulkNote} maxlength="500" rows="2"></textarea>
			</div>
		{:else if bulkAction === 'rematch'}
			<p class="muted">The worker matches them again on its next passes.</p>
		{:else}
			<p class="muted">
				Say which variant they all are, for releases whose names never said it. Title and season stay
				as each release reads. They are confirmed and matched again, completing active claims that fit.
			</p>
			<div class="field">
				<label for="bulk-variant">Variant</label>
				<Select id="bulk-variant" value={bulkVariant}
					onchange={(v) => { bulkVariant = v; previewBulk(); }}
					options={[{ value: '', label: 'Pick a variant' }, ...variants.map((v) => ({ value: v.key, label: v.label }))]} />
			</div>
			{#each qualifierDefs as q (q.key)}
				<div class="field">
					<label for={`bulk-q-${q.key}`}>{q.label}</label>
					<Select id={`bulk-q-${q.key}`} value={bulkQualifiers[q.key] ?? ''}
						onchange={(v) => { bulkQualifiers = { ...bulkQualifiers, [q.key]: v }; previewBulk(); }}
						options={[{ value: '', label: 'As each name says' }, ...q.values.map((x) => ({ value: x.key, label: x.label }))]} />
				</div>
			{/each}
		{/if}
		{#if bulkError}<p class="error" role="alert">{bulkError}</p>{/if}
		<div class="actions">
			<button type="button" class="secondary" data-autofocus onclick={() => (bulkOpen = false)}>Cancel</button>
			<button type="submit" disabled={bulkBusy || !bulkCount}>
				{BULK_ACTIONS.find((a) => a.value === bulkAction)?.label.replace(' all', '').replace(' to a variant', '')}
				{bulkCount === null ? '…' : `${bulkCount.toLocaleString()} sighting${bulkCount === 1 ? '' : 's'}`}
			</button>
		</div>
	</form>
</Modal>
