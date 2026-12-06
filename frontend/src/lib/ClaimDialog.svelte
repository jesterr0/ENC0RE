<script lang="ts">
	// The claim table (ClaimTable) in a dialog:
	//   open(work, seasonLabel)  claim one movie or season (Browse, Suggestions,
	//                            "Claim another season"); work.variant_key, when
	//                            set, is the first row's variant
	//   edit(claim)              change an existing claim's variant, season or notes
	import { api, type ClaimInfo, type Group, type WorkRef } from './api.ts';
	import ClaimTable from './ClaimTable.svelte';
	import Modal from './components/Modal.svelte';
	import { session } from './session.svelte.ts';

	let { onclaimed }: { onclaimed: () => void } = $props();

	let shown = $state(false);
	let profile = $state<Group['profile'] | null>(null);
	let work = $state<WorkRef | null>(null);
	let scope = $state('');
	let editing = $state<ClaimInfo | null>(null);
	let error = $state<string | null>(null);
	// Remounts the table for every opening, so it starts from a clean state.
	let opened = $state(0);

	const scopeOf = (w: { media_type: string; season_number: number | null }) =>
		w.media_type === 'movie' ? 'Movie' : `Season ${w.season_number}`;

	async function load() {
		error = null;
		try {
			profile ??= (await api.group()).profile;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	export async function open(target: WorkRef, seasonLabel: string | null = null) {
		editing = null;
		work = target;
		scope = target.media_type === 'movie' ? 'Movie' : (seasonLabel ?? scopeOf(target));
		opened++;
		shown = true;
		await load();
	}

	export async function edit(claim: ClaimInfo) {
		editing = claim;
		work = claim;
		scope = scopeOf(claim);
		opened++;
		shown = true;
		await load();
	}

	function saved() {
		shown = false;
		onclaimed();
	}
</script>

<Modal bind:open={shown} dismissable={false} class="sm:max-w-3xl"
	title={editing ? `Edit claim: ${editing.title}` : `Claim ${scope}`}>
	{#if editing}
		<p class="muted scope">
			{scopeOf(editing)} · {editing.variant_label}
			{#if editing.member !== session.info?.user?.username}· claimed by {editing.member}{/if}
		</p>
	{/if}
	{#if error}
		<p class="error" role="alert">{error}</p>
	{:else if !profile || !work}
		<p class="muted">Loading…</p>
	{:else}
		{#key opened}
			<ClaimTable
				{profile}
				work={{ media_type: work.media_type, tmdb_id: work.tmdb_id, season_number: work.season_number }}
				{scope}
				initial={editing ? null : work.variant_key || null}
				{editing}
				notesAllowed={!editing || editing.member === session.info?.user?.username}
				onsaved={saved}
				oncancel={() => (shown = false)}
			/>
		{/key}
	{/if}
</Modal>

<style>
	.scope {
		margin: 0;
	}
</style>
