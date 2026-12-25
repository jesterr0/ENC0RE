<script lang="ts">
	import PublicLabel from '#lib/components/PublicLabel.svelte';
	import { timestampDate } from '#lib/format.ts';
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import { api, type ClaimInfo } from '#lib/api.ts';
	import { session } from '#lib/session.svelte.ts';
	import ClaimDeleteDialog from '#lib/ClaimDeleteDialog.svelte';
	import ClaimDialog from '#lib/ClaimDialog.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import Select from '#lib/components/Select.svelte';
	import Segmented from '#lib/components/Segmented.svelte';
	import MemberName from '#lib/MemberName.svelte';
	import ClaimPoster from '#lib/ClaimPoster.svelte';

	type Action = { kind: 'release' | 'extend' | 'request' | 'complete'; claim: ClaimInfo };

	const isManager = $derived(isStaff(session.info?.user?.role));
	// Manual completion follows the group's setting: Admins always, Managers when allowed.
	let managerCanComplete = $state(false);
	const canComplete = $derived(isAdmin(session.info?.user?.role) || (isManager && managerCanComplete));
	let view = $state<'mine' | 'all'>('mine');
	let claims = $state<ClaimInfo[] | null>(null);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);
	let action = $state<Action | null>(null);
	let actionError = $state<string | null>(null);
	let actionBusy = $state(false);
	let dialogOpen = $state(false);
	let claimDialog: ClaimDialog;
	let deleteDialog: ClaimDeleteDialog;

	let search = $state('');
	let typeFilter = $state<'' | 'movie' | 'tv'>('');
	let sort = $state<'expiry' | 'newest' | 'oldest' | 'title'>('expiry');

	// The page loads every active claim, so filtering and ordering happen here.
	const shown = $derived.by(() => {
		const needle = search.trim().toLowerCase();
		const rows = (claims ?? []).filter(
			(c) =>
				(!typeFilter || c.media_type === typeFilter) &&
				(!needle || c.title.toLowerCase().includes(needle) || c.member.toLowerCase().includes(needle))
		);
		const time = (v: string | null) => (v ? Date.parse(v) : Infinity);
		const by = {
			expiry: (a: ClaimInfo, b: ClaimInfo) => time(a.expires_at) - time(b.expires_at),
			newest: (a: ClaimInfo, b: ClaimInfo) => time(b.created_at) - time(a.created_at),
			oldest: (a: ClaimInfo, b: ClaimInfo) => time(a.created_at) - time(b.created_at),
			title: (a: ClaimInfo, b: ClaimInfo) =>
				a.title.localeCompare(b.title) || (a.season_number ?? -1) - (b.season_number ?? -1)
		}[sort];
		return rows.toSorted(by);
	});
	const filtering = $derived(search.trim() !== '' || typeFilter !== '');

	const expiring = $derived((claims ?? []).filter((c) => c.expiring_soon));
	const ownClaim = $derived(action?.claim.member === session.info?.user?.username);

	async function reload() {
		try {
			claims = view === 'all' ? await api.activeClaims() : await api.myClaims();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		if (!isManager) return;
		api.group().then((g) => (managerCanComplete = g.manual_completion_role === 'manager')).catch(() => {});
	});

	$effect(() => {
		void view;
		claims = null;
		reload();
	});

	async function renew(c: ClaimInfo) {
		error = null;
		notice = null;
		try {
			const r = await api.renewClaim(c.id);
			notice = `Renewed ${c.title} until ${date(r.expires_at)}.`;
			await reload();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function ask(kind: Action['kind'], claim: ClaimInfo) {
		action = { kind, claim };
		actionError = null;
		dialogOpen = true;
	}

	async function submitAction(event: SubmitEvent) {
		event.preventDefault();
		if (!action || actionBusy) return;
		actionBusy = true;
		actionError = null;
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const reason = String(form.get('reason') ?? '');
		try {
			if (action.kind === 'release') await api.cancelClaim(action.claim.id, reason);
			else if (action.kind === 'complete') {
				await api.completeClaim(action.claim.id, reason.trim(), null);
				notice = `Claim on ${action.claim.title} completed.`;
			}
			else if (action.kind === 'extend') {
				await api.extendClaim(action.claim.id, Number(form.get('days')), reason);
			} else {
				const url = String(form.get('release_url') ?? '').trim();
				await api.requestClaimCompletion(action.claim.id, reason.trim(), url || null);
				notice = `Completion requested for ${action.claim.title}.`;
			}
			dialogOpen = false;
			await reload();
		} catch (e) {
			actionError = (e as Error).message;
		} finally {
			actionBusy = false;
		}
	}

	function scope(c: ClaimInfo) {
		return c.media_type === 'movie' ? 'Movie' : `Season ${c.season_number}`;
	}

	function date(value: string | null) {
		return value ? timestampDate(value) : '';
	}
</script>

<main>
	<h1>{view === 'all' ? 'All active claims' : 'My claims'}</h1>
	{#if isManager}
		<div class="tabs">
			<Segmented label="Whose claims" value={view} onchange={(v) => (view = v)} options={[
				{ value: 'mine', label: 'Mine' },
				{ value: 'all', label: 'Everyone' }
			]} />
		</div>
	{/if}

	{#if view === 'mine' && expiring.length}
		<p class="warning" role="status">
			{expiring.length === 1 ? '1 claim expires' : `${expiring.length} claims expire`} soon. Renew to keep
			{expiring.length === 1 ? 'it' : 'them'}.
		</p>
	{/if}
	{#if notice}<p class="ok" role="status">{notice}</p>{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}

	{#if claims === null}
		<p class="muted">Loading…</p>
	{:else if claims.length === 0}
		<p class="muted">
			No active claims.{#if view === 'mine'}{' '}<a href="/browse">Find something to claim.</a>{/if}
		</p>
	{:else}
		<div class="filters">
			<input type="search" bind:value={search} aria-label="Search claims" maxlength="100"
				placeholder={view === 'all' ? 'Search title or member' : 'Search title'} autocomplete="off" />
			<Select id="claim-type" aria-label="Type" bind:value={typeFilter} options={[
				{ value: '', label: 'All types' },
				{ value: 'movie', label: 'Movies' },
				{ value: 'tv', label: 'Seasons' }
			]} />
			<Select id="claim-sort" aria-label="Order by" bind:value={sort} options={[
				{ value: 'expiry', label: 'Soonest expiry' },
				{ value: 'newest', label: 'Newest claimed' },
				{ value: 'oldest', label: 'Oldest claimed' },
				{ value: 'title', label: 'Title A–Z' }
			]} />
		</div>
		{#if filtering}
			<p class="muted small">{shown.length} of {claims.length} shown</p>
		{/if}
		<ul class="list">
			{#each shown as c (c.id)}
				<li class="card" class:soon={c.expiring_soon}>
					<div class="claim">
						<ClaimPoster path={c.poster_path} />
						<div>
							<a href={`/title/${c.media_type}/${c.tmdb_id}`}><strong>{c.title}{#if c.media_type === 'movie' && c.year}{` (${c.year})`}{/if}</strong></a>
							<span class="muted">· {scope(c)} · {c.variant_label}</span>
							<PublicLabel label={c.public_label} />
							<div class="muted small">
								{#if view === 'all'}<MemberName name={c.member} />{' · '}{/if}Claimed {date(c.created_at)}
								{#if c.expires_at}
									· <span class:due={c.expiring_soon}>expires {date(c.expires_at)}</span>
								{/if}
							</div>
							{#if c.notes}<p class="notes small"><span class="muted">Notes:</span> {c.notes}</p>{/if}
						</div>
					</div>
					<div class="actions">
						{#if view === 'mine'}
							{#if c.completion_request_pending}
								<span class="muted">Completion pending review</span>
							{:else}
								<button type="button" class="secondary" onclick={() => ask('request', c)}>Request completion…</button>
							{/if}
						{/if}
						{#if view === 'mine' && c.expires_at}
							<button type="button" onclick={() => renew(c)}>Renew</button>
						{/if}
						{#if view === 'all' && canComplete}
							<button type="button" class="secondary" onclick={() => ask('complete', c)}>Complete…</button>
						{/if}
						{#if view === 'all' && c.expires_at}
							<button type="button" class="secondary" onclick={() => ask('extend', c)}>Extend</button>
						{/if}
						<button type="button" class="secondary" onclick={() => claimDialog.edit(c)}>Edit</button>
						<button type="button" class="secondary" onclick={() => ask('release', c)}>Release</button>
						<button type="button" class="secondary" onclick={() => deleteDialog.open(c)}>Delete</button>
					</div>
				</li>
			{/each}
		</ul>
	{/if}
</main>

<ClaimDialog bind:this={claimDialog} onclaimed={reload} />
<ClaimDeleteDialog bind:this={deleteDialog} ondeleted={reload} />

<Modal bind:open={dialogOpen} dismissable={false} onclosed={() => (action = null)}
	title={action?.kind === 'request' ? 'Request claim completion' : action?.kind === 'complete' ? 'Complete this claim?' : action?.kind === 'extend' ? 'Extend this claim?' : 'Release this claim?'}>
	{#if action}
		<p>
			<strong>{action.claim.title}</strong> · {scope(action.claim)} · {action.claim.variant_label}
			{#if !ownClaim}<span class="muted"> · claimed by {action.claim.member}</span>{/if}
		</p>
		{#if action.kind === 'release'}
			<p class="muted">Anyone can claim it again. The claim stays in history as cancelled; to remove it
				for good, use Delete.</p>
		{:else if action.kind === 'complete'}
			<p class="muted">Marks the claim complete as if its release had been matched: the member earns its
				contribution points and is notified. Use it when you've verified the release yourself.</p>
		{/if}
		<form class="stack" onsubmit={submitAction}>
			{#if action.kind === 'extend'}
				<div class="field">
					<label for="extend-days">Extra days</label>
					<input id="extend-days" name="days" type="number" inputmode="numeric" min="1" max="365"
						value="7" required />
				</div>
			{/if}
			{#if action.kind === 'request'}
				<p class="muted">Your claim stays active during review. If approved, the reason appears in claim history.</p>
				<div class="field">
					<label for="completion-reason">Reason for completion</label>
					<textarea id="completion-reason" name="reason" rows="3" maxlength="500" required></textarea>
				</div>
				<div class="field">
					<label for="completion-url">Release link (optional)</label>
					<input id="completion-url" name="release_url" type="url" maxlength="2083" />
				</div>
			{:else if action.kind === 'complete'}
				<div class="field">
					<label for="complete-reason">Reason (recorded in the claim's history)</label>
					<input id="complete-reason" name="reason" maxlength="500" required autocomplete="off" />
				</div>
			{:else if action.kind === 'extend' || !ownClaim}
				<div class="field">
					<label for="action-reason">Reason (recorded in the claim's history)</label>
					<input id="action-reason" name="reason" maxlength="500" required autocomplete="off" />
				</div>
			{/if}
			{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
			<div class="row-end">
				<!-- Initial focus on the safe action of a destructive confirm. -->
				<button type="button" class="secondary" data-autofocus disabled={actionBusy} onclick={() => (dialogOpen = false)}>
					{action.kind === 'request' ? 'Cancel' : 'Keep'}
				</button>
				<button type="submit" disabled={actionBusy}>
					{action.kind === 'request' ? 'Send request' : action.kind === 'complete' ? 'Complete' : action.kind === 'extend' ? 'Extend' : 'Release'}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	@layer components {
		.tabs {
			margin-bottom: 1rem;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			margin-bottom: 0.75rem;
		}
		.filters input {
			flex: 1 1 14rem;
		}
		.list {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.6rem;
		}
		.list li {
			display: flex;
			justify-content: space-between;
			align-items: center;
			flex-wrap: wrap;
			gap: 0.75rem;
		}
		.claim {
			display: flex;
			align-items: center;
			gap: var(--space-3);
			min-inline-size: 0;
		}
		.list li.soon {
			border-left: 4px solid var(--danger);
		}
		.actions,
		.row-end {
			display: flex;
			gap: 0.5rem;
			justify-content: end;
		}
		.actions {
			flex-wrap: wrap;
			align-items: center;
		}
		.notes {
			margin: 0.25rem 0 0;
			white-space: pre-line;
		}
		.small {
			font-size: var(--text-sm);
		}
		.due {
			color: var(--danger);
			font-weight: 600;
		}
		.warning {
			border-left: 4px solid var(--danger);
			padding: 0.5rem 0.75rem;
			background: var(--surface);
		}
	}
</style>
