<script lang="ts">
	// Claim confirmation. Shows the exact scope and the same eligibility result the
	// server enforces (GET /api/claims/check), then POSTs the claim.
	import { api, ApiError, type Eligibility, type WorkRef } from './api.ts';

	let { onclaimed }: { onclaimed: () => void } = $props();

	let dialog: HTMLDialogElement;
	let work = $state<WorkRef | null>(null);
	let seasonLabel = $state<string | null>(null);
	let elig = $state<Eligibility | null>(null);
	let error = $state<string | null>(null);
	let confirmRelease = $state(false);
	let busy = $state(false);

	export async function open(target: WorkRef, season: string | null) {
		work = target;
		seasonLabel = season;
		elig = null;
		error = null;
		confirmRelease = false;
		dialog.showModal();
		try {
			elig = await api.checkClaim(target);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!work) return;
		busy = true;
		error = null;
		try {
			await api.createClaim(work, confirmRelease);
			dialog.close();
			onclaimed();
		} catch (e) {
			error = (e as Error).message;
			// Someone else won the race or rules changed: show the fresh state.
			if (e instanceof ApiError && e.code) elig = await api.checkClaim(work).catch(() => elig);
		} finally {
			busy = false;
		}
	}

	const canClaim = $derived(
		!!elig && !elig.blocked && (!elig.needs_confirmation || confirmRelease)
	);
</script>

<dialog bind:this={dialog} aria-labelledby="claim-title" closedby="any">
	<h1 id="claim-title">Claim this?</h1>
	{#if work}
		<dl class="scope">
			<dt>Title</dt>
			<dd>{elig?.title ?? '…'}</dd>
			<dt>Scope</dt>
			<dd>{work.media_type === 'movie' ? 'Movie' : (seasonLabel ?? `Season ${work.season_number}`)}</dd>
			<dt>Variant</dt>
			<dd>{elig?.variant_label ?? work.variant_key}</dd>
		</dl>
	{/if}

	{#if elig}
		{#if elig.claim_limit !== null}
			<p class="muted">You have {elig.active_claims} of {elig.claim_limit} active claims.</p>
		{/if}
		{#if elig.releases.length}
			<div class="releases">
				<p><strong>A release of this variant already exists:</strong></p>
				<ul>
					{#each elig.releases as r (r.id)}
						<li>{r.title} <span class="muted">· seen {new Date(r.first_seen_at).toLocaleDateString()}</span></li>
					{/each}
				</ul>
			</div>
		{/if}
		{#if elig.blocked_message}
			<p class="error" role="alert">{elig.blocked_message}</p>
		{/if}
	{:else if !error}
		<p class="muted">Checking…</p>
	{/if}
	{#if error && error !== elig?.blocked_message}<p class="error" role="alert">{error}</p>{/if}

	<form method="dialog" onsubmit={submit} class="stack">
		{#if elig?.needs_confirmation && !elig.blocked}
			<label class="inline">
				<input type="checkbox" bind:checked={confirmRelease} /> Claim it anyway
			</label>
		{/if}
		<div class="actions">
			<button type="button" class="secondary" onclick={() => dialog.close()}>Cancel</button>
			<!-- No autofocus: Claim is disabled until the check returns, so focus lands on Cancel. -->
			<button type="submit" disabled={!canClaim || busy}>Claim</button>
		</div>
	</form>
</dialog>

<style>
	h1 {
		font-size: var(--text-xl);
		margin: 0 0 0.75rem;
	}
	.scope {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 1rem;
		margin: 0 0 0.75rem;
	}
	.scope dt {
		color: var(--muted);
	}
	.scope dd {
		margin: 0;
		font-weight: 600;
	}
	.releases ul {
		margin: 0.25rem 0 0.75rem;
		padding-left: 1.25rem;
	}
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
	}
	.actions {
		display: flex;
		justify-content: end;
		gap: 0.5rem;
	}
</style>
