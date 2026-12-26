<script lang="ts">
	// Every claim goes through this dialog, around the claim table (ClaimTable).
	// It is the only place a member picks a season: pages list titles, not seasons.
	//   open(work, { source })  claim a movie or a series. For a series the dialog
	//       loads the title's seasons and offers them, plus "Another season
	//       number…" for one TMDB doesn't list (decision 0002). work.season_number
	//       preselects a season (null: the first one still open); work.variant_key,
	//       when set, is the first row's variant; `source` says where a typed
	//       number came from (a TMDB episode-group part)
	//   edit(claim)  change an existing claim's variant, season or notes
	import { api, type ClaimInfo, type Group, type TitleHistory, type WorkRef } from './api.ts';
	import ClaimTable from './ClaimTable.svelte';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';
	import { session } from './session.svelte.ts';

	let { onclaimed }: { onclaimed: () => void } = $props();

	const OTHER = 'other';

	let shown = $state(false);
	let profile = $state<Group['profile'] | null>(null);
	let history = $state<TitleHistory | null>(null);
	let work = $state<WorkRef | null>(null);
	let editing = $state<ClaimInfo | null>(null);
	let error = $state<string | null>(null);
	let picked = $state('');
	let otherNumber = $state<number | null>(null);
	let source = $state<string | null>(null);
	// Remounts the table for every opening, so it starts from a clean state.
	let opened = $state(0);

	const scopeOf = (season: number | null) =>
		season === null ? 'Movie' : season === 0 ? 'Specials' : `Season ${season}`;

	const active = $derived(history?.claims.filter((c) => c.state === 'active') ?? []);
	const blockOf = (season: number) =>
		history?.blocks.find((b) => b.season_number === null || b.season_number === season) ?? null;
	const claimedIn = (season: number) =>
		new Set(
			active.filter((c) => c.season_number === season && profile?.variants.some((v) => v.key === c.variant_key))
				.map((c) => c.variant_key)
		).size;

	// TMDB's seasons in order, specials last, then unlisted ones with a claim or release.
	const seasons = $derived(
		[...(history?.seasons ?? [])]
			.sort((a, b) => (a.season_number === 0 ? 1 : b.season_number === 0 ? -1 : a.season_number - b.season_number))
			.map((s) => {
				const n = s.season_number;
				const total = profile?.variants.length ?? 0;
				const detail = blockOf(n)
					? 'blocked'
					: total && claimedIn(n) >= total
						? 'all claimed'
						: claimedIn(n)
							? `${claimedIn(n)} claimed`
							: s.listed
								? ''
								: 'not on TMDB';
				return { n, label: scopeOf(n), detail, open: !blockOf(n) && claimedIn(n) < total };
			})
	);

	const season = $derived.by<number | null>(() => {
		if (!work || work.media_type === 'movie') return null;
		if (editing) return editing.season_number;
		if (picked === OTHER) {
			return typeof otherNumber === 'number' && otherNumber >= 0 && otherNumber <= 9999
				? Math.trunc(otherNumber)
				: null;
		}
		return picked === '' ? null : Number(picked);
	});
	const titleBlocked = $derived(!editing && !!history?.blocks.some((b) => b.season_number === null));

	async function load(target: WorkRef) {
		error = null;
		try {
			const [group, h] = await Promise.all([
				profile ? null : api.cachedGroup(),
				editing ? null : api.titleHistory(target.media_type, target.tmdb_id)
			]);
			if (group) profile = group.profile;
			history = h;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	export async function open(target: WorkRef, options: { source?: string | null } = {}) {
		editing = null;
		history = null;
		work = target;
		source = options.source ?? null;
		picked = '';
		otherNumber = null;
		opened++;
		shown = true;
		await load(target);
		if (target.media_type !== 'tv') return;
		const wanted = target.season_number;
		if (wanted !== null && seasons.some((s) => s.n === wanted)) picked = String(wanted);
		else if (wanted !== null) {
			picked = OTHER;
			otherNumber = wanted;
		} else {
			const first = seasons.find((s) => s.open && s.n > 0) ?? seasons.find((s) => s.open) ?? seasons[0];
			picked = first ? String(first.n) : OTHER;
		}
	}

	export async function edit(claim: ClaimInfo) {
		editing = claim;
		history = null;
		work = claim;
		source = null;
		opened++;
		shown = true;
		await load(claim);
	}

	function pickSeason(value: string) {
		picked = value;
		source = null;
		// Most often the next one: S02 of a show TMDB has as one long season.
		if (value === OTHER && typeof otherNumber !== 'number')
			otherNumber = Math.min(Math.max(0, ...seasons.map((s) => s.n)) + 1, 9999);
	}

	const taken = (key: string) =>
		active.some((c) => c.season_number === season && c.variant_key === key);

	function saved() {
		shown = false;
		onclaimed();
	}

	const title = $derived(
		editing
			? `Edit claim: ${editing.title}`
			: `Claim ${history?.title ?? ''}`.trim()
	);
</script>

<Modal bind:open={shown} dismissable={false} class="sm:max-w-3xl" {title}>
	{#if editing}
		<p class="muted lead">
			{scopeOf(editing.season_number)} · {editing.variant_label}
			{#if editing.member !== session.info?.user?.username}· claimed by {editing.member}{/if}
		</p>
	{/if}

	{#if error}
		<p class="error" role="alert">{error}</p>
	{:else if !profile || !work || (!editing && !history)}
		<p class="muted">Loading…</p>
	{:else if titleBlocked}
		<p class="error" role="alert">
			<strong>Claims are blocked here.</strong>
			{history?.blocks.find((b) => b.season_number === null)?.reason}
		</p>
	{:else}
		{#if work.media_type === 'tv' && !editing}
			<div class="season-row">
				<div class="field">
					<label for="claim-season">Season</label>
					<Select class="w-full" id="claim-season" value={picked} onchange={pickSeason} options={[
						...seasons.map((s) => ({
							value: String(s.n),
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
					{#if source}From {source}.{:else}For a season TMDB doesn't list, numbered the way releases number
						it (S02 of a show TMDB has as one long season).{/if}
				</p>
			{/if}
		{/if}

		<!-- Once the season is preselected; from then on the table stays put while it changes. -->
		{#if work.media_type === 'movie' || editing || picked}
			{#key opened}
				<ClaimTable
					{profile}
					work={{ media_type: work.media_type, tmdb_id: work.tmdb_id, season_number: season }}
					scope={work.media_type === 'tv' && season === null ? 'season' : scopeOf(season)}
					initial={editing ? null : work.variant_key || null}
					{editing}
					notesAllowed={!editing || editing.member === session.info?.user?.username}
					{taken}
					onsaved={saved}
					oncancel={() => (shown = false)}
				/>
			{/key}
		{/if}
	{/if}
</Modal>

<style>
	@layer components {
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
		@media (width < 40rem) {
			.season-row {
				display: grid;
				grid-template-columns: minmax(0, 1fr);
			}
			.season-row input { inline-size: 100%; }
			.season-row input,
			.season-row :global(.app-select) {
				min-block-size: 2.75rem;
			}
		}
		.hint {
			margin: 0;
			font-size: var(--text-sm);
		}
	}
</style>
