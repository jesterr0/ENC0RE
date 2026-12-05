<script lang="ts">
	// Claim confirmation. Shows the exact scope and the same eligibility result the
	// server enforces (GET /api/claims/check), then POSTs the claim. Optional
	// qualifiers (cut, extra; decision 0003) make it a separate unit of work, so
	// changing one checks again.
	import { api, ApiError, type Eligibility, type Qualifier, type WorkRef } from './api.ts';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';
	import { reward } from './requests.ts';

	let { onclaimed }: { onclaimed: () => void } = $props();

	let shown = $state(false);
	let work = $state<WorkRef | null>(null);
	let seasonLabel = $state<string | null>(null);
	let elig = $state<Eligibility | null>(null);
	let error = $state<string | null>(null);
	let confirmRelease = $state(false);
	// A season TMDB doesn't list (decision 0002) needs its own confirmation.
	let confirmUnlisted = $state(false);
	let busy = $state(false);
	let qualifiers = $state<Qualifier[]>([]);
	// Qualifier key -> chosen value key; '' is none.
	let chosen = $state<Record<string, string>>({});
	// Answers to an older choice are dropped.
	let checkSeq = 0;

	async function check() {
		if (!work) return;
		const seq = ++checkSeq;
		elig = null;
		error = null;
		confirmRelease = false;
		try {
			const result = await api.checkClaim(work, chosen);
			if (seq === checkSeq) elig = result;
		} catch (e) {
			if (seq === checkSeq) error = (e as Error).message;
		}
	}

	export async function open(
		target: WorkRef,
		season: string | null,
		preset: Record<string, string> = {}
	) {
		work = target;
		seasonLabel = season;
		confirmUnlisted = false;
		chosen = { ...preset };
		shown = true;
		qualifiers = await api.qualifiers().catch(() => []);
		await check();
	}

	function choose(key: string, value: string) {
		chosen = { ...chosen, [key]: value };
		check();
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!work) return;
		busy = true;
		error = null;
		try {
			await api.createClaim(work, confirmRelease, confirmUnlisted, chosen);
			shown = false;
			onclaimed();
		} catch (e) {
			error = (e as Error).message;
			// Someone else won the race or rules changed: show the fresh state.
			if (e instanceof ApiError && e.code) elig = await api.checkClaim(work, chosen).catch(() => elig);
		} finally {
			busy = false;
		}
	}

	const canClaim = $derived(
		!!elig &&
			!elig.blocked &&
			(!elig.needs_confirmation || confirmRelease) &&
			(elig.season_listed || confirmUnlisted)
	);
</script>

<Modal bind:open={shown} title="Claim this?">
	{#if work}
		<dl class="scope">
			<dt>Title</dt>
			<dd>{elig?.title ?? '…'}</dd>
			<dt>Scope</dt>
			<dd>{work.media_type === 'movie' ? 'Movie' : (seasonLabel ?? `Season ${work.season_number}`)}</dd>
			<dt>Variant</dt>
			<dd>{elig?.variant_label ?? '…'}</dd>
		</dl>
		{#if qualifiers.length && elig?.blocked !== 'title_blocked'}
			<div class="qualifiers">
				{#each qualifiers as q (q.key)}
					<div class="field">
						<label for={`claim-q-${q.key}`}>{q.label}</label>
						<Select id={`claim-q-${q.key}`} value={chosen[q.key] ?? ''}
							onchange={(v) => choose(q.key, v)}
							options={[{ value: '', label: 'None' }, ...q.values.map((v) => ({ value: v.key, label: v.label }))]} />
					</div>
				{/each}
			</div>
		{/if}
	{/if}

	{#if elig?.blocked === 'title_blocked'}
		<!-- A manager's block (docs/scope/blocked-titles.md): the reason replaces the rest. -->
		<p class="title-blocked" role="alert"><strong>Claims are blocked here.</strong> {elig.blocked_message}</p>
	{:else if elig}
		{#if elig.unlisted_message}
			<p class="unlisted" id="unlisted-note">{elig.unlisted_message}</p>
		{/if}
		{#if elig.requested_on.length}
			<p class="requested">
				<strong>Requested</strong> on
				{#each elig.requested_on as r, i (i)}
					{#if i > 0}, {/if}{#if r.url}<a href={r.url} rel="noopener noreferrer" target="_blank">{r.source}</a
						>{:else}{r.source}{/if}{#if reward(r.reward_amount, r.reward_unit)}
						({reward(r.reward_amount, r.reward_unit)}){/if}
				{/each}.
			</p>
		{/if}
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

	<form onsubmit={submit} class="stack">
		{#if elig && !elig.season_listed && !elig.blocked}
			<label class="inline">
				<input type="checkbox" bind:checked={confirmUnlisted} aria-describedby="unlisted-note" />
				Claim Season {work?.season_number} anyway
			</label>
		{/if}
		{#if elig?.needs_confirmation && !elig.blocked}
			<label class="inline">
				<input type="checkbox" bind:checked={confirmRelease} /> Claim it anyway
			</label>
		{/if}
		<div class="actions">
			<button type="button" class="secondary" onclick={() => (shown = false)}>Cancel</button>
			<!-- No autofocus: Claim is disabled until the check returns, so focus lands on Cancel. -->
			<button type="submit" disabled={!canClaim || busy}>Claim</button>
		</div>
	</form>
</Modal>

<style>
	.title-blocked {
		margin: 0;
		padding: 0.6rem 0.8rem;
		border-left: 3px solid var(--danger);
		background: var(--raised);
	}
	.scope {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 1rem;
		margin: 0;
	}
	.scope dt {
		color: var(--muted);
	}
	.scope dd {
		margin: 0;
		font-weight: 600;
	}
	.qualifiers {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-block-start: 0.75rem;
	}
	.unlisted,
	.requested {
		margin: 0.75rem 0 0;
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
