<script lang="ts" module>
	export interface SeasonChoice {
		season_number: number;
		/** "Season 2", "Specials". */
		label: string;
		/** Shown after the label in the picker only: "2 claimed", "blocked". */
		detail?: string;
	}
</script>

<script lang="ts">
	// Every claim goes through this dialog, around the claim table (ClaimTable):
	//   open(work, seasonLabel, options)  claim a movie or a season. For a series,
	//       options.seasons makes the season pickable here, including a number
	//       TMDB doesn't list ("Another season number…", decision 0002);
	//       work.variant_key, when set, is the first row's variant
	//   edit(claim)  change an existing claim's variant, season or notes
	import { api, type ClaimInfo, type Group, type WorkRef } from './api.ts';
	import ClaimTable from './ClaimTable.svelte';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';
	import { session } from './session.svelte.ts';

	let { onclaimed }: { onclaimed: () => void } = $props();

	const OTHER = 'other';

	let shown = $state(false);
	let profile = $state<Group['profile'] | null>(null);
	let work = $state<WorkRef | null>(null);
	let label = $state<string | null>(null);
	let editing = $state<ClaimInfo | null>(null);
	let error = $state<string | null>(null);
	// Series: the seasons to pick from (empty: the season is fixed) and the choice.
	let seasons = $state<SeasonChoice[]>([]);
	let picked = $state('');
	let otherNumber = $state<number | null>(null);
	// Where a typed number came from ("TMDB “DVD order”: Part 2"), shown as a note.
	let source = $state<string | null>(null);
	let taken = $state<(season: number | null, key: string) => boolean>(() => false);
	// Remounts the table for every opening, so it starts from a clean state.
	let opened = $state(0);

	const scopeOf = (season: number | null) =>
		season === null ? 'Movie' : season === 0 ? 'Specials' : `Season ${season}`;

	// The season the table claims: the picked one, or the typed number.
	const season = $derived.by<number | null>(() => {
		if (!work || work.media_type === 'movie') return null;
		if (!seasons.length) return work.season_number;
		if (picked === OTHER) {
			return typeof otherNumber === 'number' && otherNumber >= 0 && otherNumber <= 9999
				? Math.trunc(otherNumber)
				: null;
		}
		return Number(picked);
	});
	const scope = $derived(
		season === null
			? ''
			: (seasons.find((s) => s.season_number === season)?.label ??
					(season === work?.season_number && label ? label : scopeOf(season)))
	);

	async function load() {
		error = null;
		try {
			profile ??= (await api.group()).profile;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	export async function open(
		target: WorkRef,
		seasonLabel: string | null = null,
		options: {
			seasons?: SeasonChoice[];
			/** Where a season number came from, shown under it. */
			source?: string | null;
			taken?: (season: number | null, variantKey: string) => boolean;
		} = {}
	) {
		editing = null;
		work = target;
		label = seasonLabel;
		seasons = target.media_type === 'tv' ? (options.seasons ?? []) : [];
		source = options.source ?? null;
		taken = options.taken ?? (() => false);
		const listed = seasons.some((s) => s.season_number === target.season_number);
		picked = !seasons.length || listed ? String(target.season_number) : OTHER;
		otherNumber = listed ? null : target.season_number;
		opened++;
		shown = true;
		await load();
	}

	export async function edit(claim: ClaimInfo) {
		editing = claim;
		work = claim;
		label = null;
		seasons = [];
		source = null;
		taken = () => false;
		opened++;
		shown = true;
		await load();
	}

	function pickSeason(value: string) {
		picked = value;
		source = null;
	}

	function saved() {
		shown = false;
		onclaimed();
	}
</script>

<Modal bind:open={shown} dismissable={false} class="sm:max-w-3xl"
	title={editing ? `Edit claim: ${editing.title}` : scope ? `Claim ${scope}` : 'Claim'}>
	{#if editing}
		<p class="muted lead">
			{scopeOf(editing.season_number)} · {editing.variant_label}
			{#if editing.member !== session.info?.user?.username}· claimed by {editing.member}{/if}
		</p>
	{:else if seasons.length}
		<div class="season-row">
			<div class="field">
				<label for="claim-season">Season</label>
				<Select id="claim-season" value={picked} onchange={pickSeason} options={[
					...seasons.map((s) => ({
						value: String(s.season_number),
						label: s.detail ? `${s.label} · ${s.detail}` : s.label
					})),
					{ value: OTHER, label: 'Another season number…' }
				]} />
			</div>
			{#if picked === OTHER}
				<div class="field">
					<label for="claim-season-number">Season number</label>
					<input id="claim-season-number" type="number" inputmode="numeric" min="0" max="9999"
						bind:value={otherNumber} oninput={() => (source = null)}
						aria-describedby="claim-season-hint" />
				</div>
			{/if}
		</div>
		{#if picked === OTHER}
			<p id="claim-season-hint" class="subtle hint">
				{#if source}From {source}.{:else}For a season TMDB doesn't list, numbered the way releases number it
					(S02 of a show TMDB has as one long season). You confirm it below.{/if}
			</p>
		{/if}
	{/if}

	{#if error}
		<p class="error" role="alert">{error}</p>
	{:else if !profile || !work}
		<p class="muted">Loading…</p>
	{:else if work.media_type === 'tv' && season === null && !editing}
		<p class="muted">Enter a season number.</p>
	{:else}
		{#key `${opened}:${season}`}
			<ClaimTable
				{profile}
				work={{ media_type: work.media_type, tmdb_id: work.tmdb_id, season_number: editing ? work.season_number : season }}
				scope={editing ? scopeOf(editing.season_number) : scope}
				initial={editing ? null : work.variant_key || null}
				{editing}
				notesAllowed={!editing || editing.member === session.info?.user?.username}
				taken={(key) => taken(season, key)}
				onsaved={saved}
				oncancel={() => (shown = false)}
			/>
		{/key}
	{/if}
</Modal>

<style>
	.lead {
		margin: 0;
	}
	.season-row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-3);
		align-items: end;
	}
	.field {
		display: grid;
		gap: var(--space-1);
	}
	.field label {
		font-size: var(--text-sm);
		font-weight: 600;
	}
	.season-row input {
		width: 8rem;
	}
	.hint {
		margin: 0;
		font-size: var(--text-sm);
	}
</style>
