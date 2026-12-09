<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import {
		api,
		type BrowseItem,
		type BrowsePage,
		type Genre,
		type HiddenWork,
		type Scope,
		type SuggestionWork
	} from '#lib/api.ts';
	import ClaimDialog from '#lib/ClaimDialog.svelte';
	import WorkTable from '#lib/WorkTable.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import Select from '#lib/components/Select.svelte';
	import { inboxUpdates } from '#lib/inbox.svelte.ts';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';
	import Ellipsis from '@lucide/svelte/icons/ellipsis';


	const params = $derived(page.url.searchParams);
	let scopes = $state<Scope[] | null>(null);
	let variantLabels = $state<Record<string, string>>({});
	let genres = $state<Genre[]>([]);
	let result = $state<BrowsePage | null>(null);
	let error = $state<string | null>(null);
	let loading = $state(false);
	let reloadTick = $state(0);
	let claimDialog: ClaimDialog;
	let removalOpen = $state(false);
	let removalTarget = $state<BrowseItem | null>(null);
	let removalReason = $state('');
	let removalBusy = $state(false);
	let removalError = $state<string | null>(null);
	let removalNotice = $state<string | null>(null);

	let lastHidden = $state<{ works: SuggestionWork[]; name: string } | null>(null);
	let hiddenList = $state<HiddenWork[] | null>(null);
	let hiding = $state(false);

	const mediaType = $derived.by(() => {
		const asked = params.get('media_type');
		if (asked === 'movie' && scopes?.includes('movie')) return 'movie';
		if (asked === 'tv' && scopes?.includes('season')) return 'tv';
		return scopes?.includes('movie') ? 'movie' : 'tv';
	});
	// Movies page by title; TV pages by series, each with its matching seasons.
	const PAGE_SIZE = { movie: 50, tv: 24 } as const;
	const pageSize = $derived(PAGE_SIZE[mediaType]);
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));

	$effect(() => {
		api.cachedGroup()
			.then((g) => {
				scopes = g.scopes;
				variantLabels = Object.fromEntries(g.profile.variants.map((v) => [v.key, v.label]));
			})
			.catch((e) => (error = e.message));
	});

	$effect(() => {
		if (!scopes?.includes(mediaType === 'movie' ? 'movie' : 'season')) return;
		let cancelled = false;
		api.genres(mediaType)
			.then((g) => { if (!cancelled) genres = g; })
			.catch((e) => { if (!cancelled) error = e.message; });
		return () => { cancelled = true; };
	});

	$effect(() => {
		if (!scopes?.includes(mediaType === 'movie' ? 'movie' : 'season')) return;
		void reloadTick;
		const query = new URLSearchParams({
			media_type: mediaType,
			page: String(pageNumber),
			page_size: String(pageSize)
		});
		if (mediaType === 'tv') query.set('group', 'series');
		const genre = params.get('genre');
		if (genre) query.set('genre', genre);
		if (params.get('requested_only') === 'true') query.set('requested_only', 'true');

		loading = true;
		error = null;
		let cancelled = false;
		api
			.suggestions(query)
			.then((r) => {
				if (cancelled) return;
				const lastPage = Math.max(1, Math.ceil((r.total ?? 0) / pageSize));
				if (r.total != null && r.page > lastPage) gotoPage(lastPage);
				else result = r;
			})
			.catch((e) => {
				if (!cancelled) error = e.message;
			})
			.finally(() => {
				if (!cancelled) loading = false;
			});
		return () => {
			cancelled = true;
		};
	});

	function applyFilters(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const next = new URLSearchParams();
		for (const [key, value] of form) if (value !== '') next.set(key, String(value));
		if (next.get('media_type') !== mediaType) next.delete('genre');
		const view = params.get('view');
		if (view) next.set('view', view);
		goto(`?${next}`, { reset: false });
	}

	function gotoPage(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		goto(`?${next}`);
	}

	function workOf(item: BrowseItem): SuggestionWork {
		return {
			media_type: item.media_type,
			tmdb_id: item.tmdb_id,
			season_number: item.season_number
		};
	}

	function label(title: string | null, tmdbId: number, season: number | null) {
		const t = title ?? `TMDb ${tmdbId}`;
		return season !== null ? `${t}, season ${season}` : t;
	}

	function openRemoval(item: BrowseItem) {
		removalTarget = item;
		removalReason = '';
		removalError = null;
		removalNotice = null;
		removalOpen = true;
	}

	async function requestRemoval(event: SubmitEvent) {
		event.preventDefault();
		const movie = removalTarget;
		if (!movie || removalBusy) return;
		removalBusy = true;
		removalError = null;
		try {
			await api.requestSuggestionRemoval(movie.tmdb_id, removalReason);
			removalOpen = false;
			removalNotice = `Sent a removal request for ${label(movie.title, movie.tmdb_id, null)}.`;
			inboxUpdates.revision++;
		} catch (e) {
			removalError = (e as Error).message;
		} finally {
			removalBusy = false;
		}
	}

	async function hide(items: BrowseItem[]) {
		if (hiding) return;
		hiding = true;
		error = null;
		try {
			const works = items.map(workOf);
			await api.hideSuggestion(works);
			lastHidden = { works, name: items[0].title ?? `TMDb ${items[0].tmdb_id}` };
			hiddenList = null;
			reloadTick++;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			hiding = false;
		}
	}

	async function undoHide() {
		if (lastHidden && await unhide(lastHidden.works)) lastHidden = null;
	}

	async function unhide(works: SuggestionWork[]) {
		error = null;
		try {
			await api.unhideSuggestion(works);
			if (hiddenList) hiddenList = await api.hiddenSuggestions();
			reloadTick++;
			return true;
		} catch (e) {
			error = (e as Error).message;
			return false;
		}
	}

	async function loadHidden(event: Event) {
		if ((event.currentTarget as HTMLDetailsElement).open && hiddenList === null) {
			try {
				hiddenList = await api.hiddenSuggestions();
			} catch (e) {
				error = (e as Error).message;
			}
		}
	}

</script>

<main>
	<h1>Suggestions</h1>
	<p class="muted">Released movies and finished seasons missing from the group’s catalog.</p>

	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={mediaType} options={[
				...(scopes?.includes('season') ? [{ value: 'tv', label: 'TV seasons' }] : []),
				...(scopes?.includes('movie') ? [{ value: 'movie', label: 'Movies' }] : [])
			]} />
		</div>
		<div class="field">
			<label for="genre">Genre</label>
			<Select id="genre" name="genre" value={params.get('genre') ?? ''} options={[
				{ value: '', label: 'Any' },
				...genres.map((g) => ({ value: String(g.id), label: g.name ?? `Genre ${g.id}` }))
			]} />
		</div>
		<label class="check">
			<input type="checkbox" name="requested_only" value="true"
				checked={params.get('requested_only') === 'true'} />
			Requested only
		</label>
		<button type="submit">Apply</button>
	</form>

	{#if lastHidden}
		<p class="undo" role="status">
			Hid {lastHidden.name}.
			<button type="button" class="secondary" onclick={undoHide}>Undo</button>
		</p>
	{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if removalNotice}<p class="ok" role="status">{removalNotice} Check your <a href="/inbox">Inbox</a> for the decision.</p>{/if}

	{#if result}
		{@const empty = result.readiness_available === false
			? mediaType === 'movie'
				? 'Movie release dates are unavailable in the synced catalog.'
				: 'Season completion dates are unavailable in the synced catalog.'
			: 'No suggestions with these filters.'}
		<WorkTable
			{result}
			{mediaType}
			{pageSize}
			{loading}
			caption="Suggestions"
			{empty}
			onpage={gotoPage}
			onclaim={(item) => claimDialog.open({
				...workOf(item), variant_key: item.requested_variant ?? ''
			})}
		>
			{#snippet extra(items)}
				<DropdownMenu.Root>
					<DropdownMenu.Trigger class="suggestion-actions"
						aria-label={`More actions for ${items[0].title ?? `TMDb ${items[0].tmdb_id}`}`}>
						<Ellipsis size={20} aria-hidden="true" />
					</DropdownMenu.Trigger>
					<DropdownMenu.Content align="end"
						style="width: max-content; min-width: min(14rem, calc(100vw - 1rem)); max-width: calc(100vw - 1rem);">
						<DropdownMenu.Item disabled={hiding} onSelect={() => hide(items)}>
							Hide from my suggestions
						</DropdownMenu.Item>
						{#if items[0].media_type === 'movie'}
							<DropdownMenu.Item disabled={removalBusy} onSelect={() => openRemoval(items[0])}>
								Request group removal
							</DropdownMenu.Item>
						{/if}
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			{/snippet}
		</WorkTable>
	{:else if loading}
		<p class="muted" role="status">Loading suggestions…</p>
	{/if}

	<details class="card hidden" ontoggle={loadHidden}>
		<summary>Hidden suggestions</summary>
		{#if hiddenList === null}
			<p class="muted">Loading…</p>
		{:else if hiddenList.length === 0}
			<p class="muted">Nothing hidden.</p>
		{:else}
			<ul>
				{#each hiddenList as h (`${h.media_type}:${h.tmdb_id}:${h.season_number}:${h.variant_key}`)}
					<li>
						{label(h.title, h.tmdb_id, h.season_number)}
						{#if h.variant_key}<span class="muted">· {variantLabels[h.variant_key] ?? h.variant_key}</span>{/if}
						<button type="button" class="secondary small" onclick={() => unhide([h])}>Show again</button>
					</li>
				{/each}
			</ul>
		{/if}
	</details>

	<ClaimDialog bind:this={claimDialog} onclaimed={() => reloadTick++} />
	<Modal bind:open={removalOpen} dismissable={false} title="Request suggestion removal">
		{#if removalTarget}
			<form class="stack" onsubmit={requestRemoval}>
				<p>Ask staff to remove <strong>{label(removalTarget.title, removalTarget.tmdb_id, null)}</strong> from Suggestions for the group.</p>
				<div class="field">
					<label for="removal-reason">Reason for staff</label>
					<textarea id="removal-reason" rows="3" maxlength="500" required data-autofocus bind:value={removalReason}></textarea>
				</div>
				{#if removalError}<p class="error" role="alert">{removalError}</p>{/if}
				<div class="row-end">
					<button type="button" class="secondary" disabled={removalBusy} onclick={() => (removalOpen = false)}>Cancel</button>
					<button type="submit" disabled={removalBusy || !removalReason.trim()}>Send request</button>
				</div>
			</form>
		{/if}
	</Modal>
</main>

<style>
	@layer components {
		:global(button.suggestion-actions) {
			display: inline-flex;
			align-items: center;
			justify-content: center;
			min-width: 2.25rem;
			min-height: 2.25rem;
			padding: 0.3rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-lg);
			background: var(--input);
			color: var(--text);
			cursor: pointer;
		}
		:global(button.suggestion-actions:hover),
		:global(button.suggestion-actions[data-state='open']) {
			background: var(--row);
		}
		.filters .check {
			display: flex;
			align-items: center;
			gap: 0.4rem;
			padding-block: 0.45rem;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
			padding: 1rem;
			margin-block-end: 1rem;
		}
		.undo {
			display: flex;
			gap: 0.75rem;
			align-items: center;
		}
		.hidden {
			margin-block-start: 2rem;
		}
		.hidden ul {
			padding-left: 1.25rem;
			display: grid;
			gap: 0.3rem;
		}
		button.small {
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
			margin-inline-start: 0.5rem;
		}
	}
</style>
