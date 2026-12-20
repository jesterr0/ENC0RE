<script lang="ts">
	import { dateTime } from '#lib/format.ts';
	import { isStaff } from '#lib/permissions.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import {
		api,
		type BrowsePage,
		type CatalogStatus,
		type Genre,
		type Scope,
		type Variant
	} from '#lib/api.ts';
	import ClaimDialog from '#lib/ClaimDialog.svelte';
	import WorkTable from '#lib/WorkTable.svelte';
	import { session } from '#lib/session.svelte.ts';
	import Select from '#lib/components/Select.svelte';


	// Filters live in the URL so a view can be bookmarked, shared, and survives reload.
	const params = $derived(page.url.searchParams);
	let scopes = $state<Scope[] | null>(null);
	const mediaType = $derived.by(() => {
		const asked = params.get('media_type');
		if (asked === 'movie' && scopes?.includes('movie')) return 'movie';
		if (asked === 'tv' && scopes?.includes('season')) return 'tv';
		return scopes?.includes('season') ? 'tv' : 'movie';
	});
	const availability = $derived(params.get('availability') === 'all' ? 'all' : 'needs');
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));
	// Movies page by title; TV pages by series, each with its matching seasons.
	const PAGE_SIZE = { movie: 50, tv: 24 } as const;
	const pageSize = $derived(PAGE_SIZE[mediaType]);

	let variants = $state<Variant[]>([]);
	let genres = $state<Genre[]>([]);
	let status = $state<CatalogStatus | null>(null);
	let result = $state<BrowsePage | null>(null);
	let error = $state<string | null>(null);
	let loading = $state(false);
	// Bumped after a claim so the page re-fetches.
	let reloadTick = $state(0);
	let claimDialog: ClaimDialog;

	const variant = $derived(params.get('variant') ?? variants[0]?.key ?? '');

	$effect(() => {
		api.catalogStatus().then((s) => (status = s));
		// The group carries the profile's variants, so Browse needs one request first.
		api.cachedGroup().then((g) => {
			scopes = g.scopes;
			variants = g.profile.variants;
		});
	});

	$effect(() => {
		const mt = mediaType;
		api.genres(mt).then((g) => (genres = g));
	});

	$effect(() => {
		if (!variant || !scopes) return;
		void reloadTick;
		const query = new URLSearchParams(params.toString());
		query.set('media_type', mediaType);
		query.set('variant', variant);
		query.set('availability', availability);
		query.set('page', String(pageNumber));
		query.set('page_size', String(pageSize));
		if (mediaType === 'tv') query.set('group', 'series');
		query.delete('view');
		for (const key of ['genre', 'year_from', 'year_to']) if (!query.get(key)) query.delete(key);

		loading = true;
		error = null;
		let cancelled = false;
		api
			.browse(query)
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
		next.set('page', '1');
		goto(`?${next}`, { reset: false });
	}

	function gotoPage(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		goto(`?${next}`);
	}

	async function refreshCatalog() {
		status = await api.requestCatalogRefresh();
	}

	function formatTime(value: string | null) {
		return value ? dateTime(value) : 'never';
	}
</script>

<main>
	<h1>Browse</h1>
	<p class="muted">Explore movies and TV seasons in the catalog and find something to claim.</p>

	{#if status && (!status.configured || !status.last_success_at)}
		<p class="notice" role="status">
			{#if !status.configured}
				The catalog is not connected yet. Set <code>ENC0RE_CATALOG_DATABASE_URL</code> and restart the
				worker.
			{:else if status.last_error}
				The first catalog sync failed: {status.last_error}
			{:else if !status.running && !status.worker_checked_in}
				No worker running. Start the worker to sync the catalog.
			{:else}
				Catalog syncing. Titles appear when the first sync finishes.
			{/if}
		</p>
	{/if}

	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={mediaType} options={[
				...(scopes?.includes('season') ? [{ value: 'tv', label: 'TV seasons' }] : []),
				...(scopes?.includes('movie') ? [{ value: 'movie', label: 'Movies' }] : [])
			]} />
		</div>
		<div class="field">
			<label for="variant">Variant</label>
			<Select id="variant" name="variant" value={variant}
				options={variants.map((v) => ({ value: v.key, label: v.label }))} />
		</div>
		<div class="field">
			<label for="availability">Show</label>
			<Select id="availability" name="availability" value={availability} options={[
				{ value: 'needs', label: 'Available' },
				{ value: 'all', label: 'Everything' }
			]} />
		</div>
		<div class="field">
			<label for="genre">Genre</label>
			<Select id="genre" name="genre" value={params.get('genre') ?? ''} options={[
				{ value: '', label: 'Any' },
				...genres.map((g) => ({ value: String(g.id), label: g.name ?? `Genre ${g.id}` }))
			]} />
		</div>
		<div class="field">
			<label for="year_from">From year</label>
			<input id="year_from" name="year_from" type="number" inputmode="numeric" min="1870" max="2200"
				value={params.get('year_from') ?? ''} />
		</div>
		<div class="field">
			<label for="year_to">To year</label>
			<input id="year_to" name="year_to" type="number" inputmode="numeric" min="1870" max="2200"
				value={params.get('year_to') ?? ''} />
		</div>
		<label class="check">
			<input type="checkbox" name="requested_only" value="true"
				checked={params.get('requested_only') === 'true'} />
			Requested only
		</label>
		<button type="submit">Apply</button>
	</form>

	{#if error}
		<p class="error" role="alert">{error}</p>
	{/if}

	{#if result}
		<WorkTable
			{result}
			{mediaType}
			{pageSize}
			{loading}
			caption={mediaType === 'tv' ? 'Series' : 'Movies'}
			onpage={gotoPage}
			onclaim={(item) =>
				claimDialog.open({
					media_type: item.media_type,
					tmdb_id: item.tmdb_id,
					season_number: item.season_number,
					variant_key: variant
				})}
		/>
	{/if}

	{#if status && isStaff(session.info?.user?.role)}
		<section class="card sync" aria-labelledby="sync-heading">
			<h2 id="sync-heading">Catalog</h2>
			<p class="muted">
				Last refresh: {formatTime(status.last_success_at)}
				{#if status.title_count != null}
					· {status.title_count.toLocaleString()} titles, {status.season_count?.toLocaleString()} seasons
				{/if}
			</p>
			{#if status.last_error}<p class="error">Last error: {status.last_error}</p>{/if}
			<button class="secondary" onclick={refreshCatalog} disabled={!status.configured || !!status.requested_at}>
				{status.requested_at ? 'Refresh requested' : 'Refresh now'}
			</button>
		</section>
	{/if}
	<ClaimDialog bind:this={claimDialog} onclaimed={() => reloadTick++} />
</main>

<style>
	@layer components {
		.notice {
			padding: 0.75rem 1rem;
			border: 1px solid var(--border);
			border-left: 4px solid var(--accent);
			border-radius: 6px;
			background: var(--surface);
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
		.filters input[type='number'] {
			width: 7rem;
		}
		.sync {
			margin-block-start: 2rem;
		}
		.sync h2 {
			margin-block-start: 0;
			font-size: var(--text-lg);
		}
	}
</style>
