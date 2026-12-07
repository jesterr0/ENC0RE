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
		type Variant,
		type WorkRef
	} from '#lib/api.ts';
	import ClaimDialog from '#lib/ClaimDialog.svelte';
	import WorkTable from '#lib/WorkTable.svelte';
	import Select from '#lib/components/Select.svelte';


	// Same URL-driven filters as Browse; availability is always "available" (unclaimed, unreleased, unblocked).
	const params = $derived(page.url.searchParams);
	let scopes = $state<Scope[] | null>(null);
	let variants = $state<Variant[]>([]);
	let genres = $state<Genre[]>([]);
	let result = $state<BrowsePage | null>(null);
	let error = $state<string | null>(null);
	let loading = $state(false);
	let reloadTick = $state(0);
	let claimDialog: ClaimDialog;

	// The last hidden unit, for Undo.
	// The last Hide, for Undo: a series hides every season shown for it.
	let lastHidden = $state<{ works: WorkRef[]; name: string } | null>(null);
	let hiddenList = $state<HiddenWork[] | null>(null);

	const mediaType = $derived.by(() => {
		const asked = params.get('media_type');
		if (asked === 'movie' && scopes?.includes('movie')) return 'movie';
		if (asked === 'tv' && scopes?.includes('season')) return 'tv';
		return scopes?.includes('season') ? 'tv' : 'movie';
	});
	// Movies page by title; TV pages by series, each with its matching seasons.
	const PAGE_SIZE = { movie: 50, tv: 24 } as const;
	const pageSize = $derived(PAGE_SIZE[mediaType]);
	// Default to the last variant (usually the highest quality) to suggest upgrades.
	const variant = $derived(params.get('variant') ?? variants.at(-1)?.key ?? '');
	const hasVariant = $derived(params.get('has_variant') ?? '');
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));

	$effect(() => {
		api.variants().then((v) => (variants = v));
		api.group().then((g) => (scopes = g.scopes));
	});

	$effect(() => {
		const mt = mediaType;
		api.genres(mt).then((g) => (genres = g));
	});

	$effect(() => {
		if (!variant || !scopes) return;
		void reloadTick;
		const query = new URLSearchParams({
			media_type: mediaType,
			variant,
			page: String(pageNumber),
			page_size: String(pageSize)
		});
		if (mediaType === 'tv') query.set('group', 'series');
		if (hasVariant && hasVariant !== variant) query.set('has_variant', hasVariant);
		const genre = params.get('genre');
		if (genre) query.set('genre', genre);
		if (params.get('requested_only') === 'true') query.set('requested_only', 'true');

		loading = true;
		error = null;
		let cancelled = false;
		api
			.suggestions(query)
			.then((r) => {
				if (!cancelled) result = r;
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
		// The cards/table choice is not a filter; keep it.
		const view = params.get('view');
		if (view) next.set('view', view);
		goto(`?${next}`, { reset: false });
	}

	function gotoPage(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		goto(`?${next}`);
	}

	function workOf(item: BrowseItem): WorkRef {
		return {
			media_type: item.media_type,
			tmdb_id: item.tmdb_id,
			season_number: item.season_number,
			variant_key: variant
		};
	}

	function label(title: string | null, tmdbId: number, season: number | null) {
		const t = title ?? `TMDb ${tmdbId}`;
		return season !== null ? `${t}, season ${season}` : t;
	}

	async function hide(items: BrowseItem[]) {
		error = null;
		try {
			const works = items.map(workOf);
			for (const work of works) await api.hideSuggestion(work);
			lastHidden = { works, name: items[0].title ?? `TMDb ${items[0].tmdb_id}` };
			hiddenList = null;
			reloadTick++;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	async function undoHide() {
		const works = lastHidden?.works ?? [];
		for (const work of works) await unhide(work);
		lastHidden = null;
	}

	async function unhide(work: WorkRef) {
		error = null;
		try {
			await api.unhideSuggestion(work);
			if (lastHidden?.works.includes(work)) lastHidden = null;
			if (hiddenList) hiddenList = await api.hiddenSuggestions();
			reloadTick++;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	async function loadHidden(event: Event) {
		if ((event.currentTarget as HTMLDetailsElement).open && hiddenList === null) {
			hiddenList = await api.hiddenSuggestions();
		}
	}

	const variantLabel = (key: string) => variants.find((v) => v.key === key)?.label ?? key;
</script>

<main>
	<h1>Suggestions</h1>
	<p class="muted">Unclaimed work you can pick up. Hide anything you won't do; it stays hidden only for you.</p>

	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={mediaType} options={[
				...(scopes?.includes('season') ? [{ value: 'tv', label: 'TV seasons' }] : []),
				...(scopes?.includes('movie') ? [{ value: 'movie', label: 'Movies' }] : [])
			]} />
		</div>
		<div class="field">
			<label for="variant">Needs</label>
			<Select id="variant" name="variant" value={variant}
				options={variants.map((v) => ({ value: v.key, label: v.label }))} />
		</div>
		<div class="field">
			<label for="has_variant">Already released in</label>
			<Select id="has_variant" name="has_variant" value={hasVariant} options={[
				{ value: '', label: 'Any or none' },
				...variants.filter((v) => v.key !== variant).map((v) => ({ value: v.key, label: v.label }))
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

	{#if result}
		<WorkTable
			{result}
			{mediaType}
			{pageSize}
			{loading}
			caption="Suggestions"
			empty="No suggestions with these filters."
			onpage={gotoPage}
			onclaim={(item) => claimDialog.open(workOf(item))}
		>
			{#snippet extra(items)}
				<button type="button" class="secondary"
					aria-label={`Hide ${items[0].title ?? `TMDb ${items[0].tmdb_id}`} from suggestions`}
					onclick={() => hide(items)}>Hide</button>
			{/snippet}
		</WorkTable>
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
						<span class="muted">· {variantLabel(h.variant_key)}</span>
						<button type="button" class="secondary small" onclick={() => unhide(h)}>Show again</button>
					</li>
				{/each}
			</ul>
		{/if}
	</details>

	<ClaimDialog bind:this={claimDialog} onclaimed={() => reloadTick++} />
</main>

<style>
	@layer components {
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
