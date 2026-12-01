<script lang="ts">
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
	import { session } from '#lib/session.svelte.ts';

	const PAGE_SIZE = 50;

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
	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);

	$effect(() => {
		api.variants().then((v) => (variants = v));
		api.catalogStatus().then((s) => (status = s));
		api.group().then((g) => (scopes = g.scopes));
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
		query.set('page_size', String(PAGE_SIZE));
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

	function year(date: string | null) {
		return date ? date.slice(0, 4) : '—';
	}

	function formatTime(value: string | null) {
		return value ? new Date(value).toLocaleString() : 'never';
	}

	const STATE_LABEL = { open: 'Needs work', claimed: 'Claimed', released: 'Released' } as const;
</script>

<main>
	<h1>Browse</h1>

	{#if status && (!status.configured || !status.last_success_at)}
		<p class="notice" role="status">
			{#if !status.configured}
				The catalog is not connected yet. Set <code>CLAIMS_CATALOG_DATABASE_URL</code> and restart the
				worker.
			{:else if status.last_error}
				The first catalog sync failed: {status.last_error}
			{:else}
				Catalog syncing. Titles appear when the first sync finishes.
			{/if}
		</p>
	{/if}

	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="media_type">Type</label>
			<select id="media_type" name="media_type" value={mediaType}>
				{#if scopes?.includes('season')}<option value="tv">TV seasons</option>{/if}
				{#if scopes?.includes('movie')}<option value="movie">Movies</option>{/if}
			</select>
		</div>
		<div class="field">
			<label for="variant">Variant</label>
			<select id="variant" name="variant" value={variant}>
				{#each variants as v (v.key)}
					<option value={v.key}>{v.label}</option>
				{/each}
			</select>
		</div>
		<div class="field">
			<label for="availability">Show</label>
			<select id="availability" name="availability" value={availability}>
				<option value="needs">Needs work</option>
				<option value="all">Everything</option>
			</select>
		</div>
		<div class="field">
			<label for="genre">Genre</label>
			<select id="genre" name="genre" value={params.get('genre') ?? ''}>
				<option value="">Any</option>
				{#each genres as g (g.id)}
					<option value={String(g.id)}>{g.name}</option>
				{/each}
			</select>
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
		<button type="submit">Apply</button>
	</form>

	{#if error}
		<p class="error" role="alert">{error}</p>
	{/if}

	{#if result}
		<p class="muted" aria-live="polite">
			{result.total.toLocaleString()} result{result.total === 1 ? '' : 's'}
			{#if loading}· updating…{/if}
		</p>

		<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="browse-caption">
			<table>
				<caption id="browse-caption" class="visually-hidden">
					{mediaType === 'tv' ? 'Seasons' : 'Movies'}, page {result.page} of {totalPages}
				</caption>
				<thead>
					<tr>
						<th scope="col">Title</th>
						{#if mediaType === 'tv'}<th scope="col">Season</th>{/if}
						<th scope="col">Year</th>
						<th scope="col">State</th>
						<th scope="col"><span class="visually-hidden">Actions</span></th>
					</tr>
				</thead>
				<tbody>
					{#each result.items as item (`${item.tmdb_id}:${item.season_number}`)}
						<tr>
							<th scope="row">{item.title ?? `TMDb ${item.tmdb_id}`}</th>
							{#if mediaType === 'tv'}
								<td data-label="Season">
									{item.season_name ?? `Season ${item.season_number}`}
									{#if item.episode_count}<span class="muted"> · {item.episode_count} ep</span>{/if}
								</td>
							{/if}
							<td data-label="Year">{year(item.release_date)}</td>
							<td data-label="State">
								<span class="state state-{item.state}">{STATE_LABEL[item.state]}</span>
								{#if item.claimed_by}<span class="muted"> by {item.claimed_by}</span>{/if}
							</td>
							<td class="row-action">
								{#if item.state !== 'claimed'}
									<button
										type="button"
										class="small"
										aria-label={`Claim ${item.title ?? item.tmdb_id}${item.season_number !== null ? `, season ${item.season_number}` : ''}`}
										onclick={() =>
											claimDialog.open(
												{
													media_type: item.media_type,
													tmdb_id: item.tmdb_id,
													season_number: item.season_number,
													variant_key: variant
												},
												item.season_name
											)}>Claim</button
									>
								{/if}
							</td>
						</tr>
					{:else}
						<tr><td colspan="5" class="muted">Nothing matches these filters.</td></tr>
					{/each}
				</tbody>
			</table>
		</div>

		<nav class="pager" aria-label="Pagination">
			<button class="secondary" disabled={pageNumber <= 1} onclick={() => gotoPage(pageNumber - 1)}>
				Previous
			</button>
			<span>Page {result.page} of {totalPages}</span>
			<button
				class="secondary"
				disabled={pageNumber >= totalPages}
				onclick={() => gotoPage(pageNumber + 1)}
			>
				Next
			</button>
		</nav>
	{/if}

	{#if status && session.info?.user?.role === 'manager'}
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
	main {
		max-width: 72rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 3rem;
	}
	.notice {
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--accent);
		border-radius: 6px;
		background: var(--surface);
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
	.table-wrapper {
		overflow: auto;
		max-inline-size: 100%;
		container-type: inline-size;
		border: 1px solid var(--border);
		border-radius: 10px;
		background: var(--surface);
	}
	table {
		width: 100%;
		border-collapse: separate;
		border-spacing: 0;
	}
	th,
	td {
		text-align: start;
		padding: 0.55rem 0.8rem;
		border-bottom: 1px solid var(--border);
	}
	thead th {
		position: sticky;
		inset-block-start: 0;
		z-index: 1;
		background: var(--surface);
		font-size: 0.85rem;
		color: var(--muted);
	}
	tbody th {
		font-weight: 550;
	}
	.row-action {
		text-align: end;
	}
	button.small {
		padding: 0.2rem 0.7rem;
		font-size: 0.9rem;
	}
	.state {
		font-weight: 600;
	}
	.state-open {
		color: var(--accent);
	}
	.state-released {
		color: var(--muted);
	}
	.pager {
		display: flex;
		gap: 1rem;
		align-items: center;
		justify-content: center;
		margin-block: 1rem;
	}
	.sync {
		margin-block-start: 2rem;
	}
	.sync h2 {
		margin-block-start: 0;
		font-size: 1.1rem;
	}
	.visually-hidden {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}

	/* Narrow containers: stack each row into a card with inline labels. */
	@container (width < 600px) {
		table,
		thead,
		tbody,
		tr,
		th,
		td {
			display: block;
		}
		thead {
			display: none;
		}
		tr {
			border-bottom: 1px solid var(--border);
			padding-block: 0.4rem;
		}
		th,
		td {
			border: 0;
			padding-block: 0.15rem;
		}
		td[data-label]::before {
			content: attr(data-label) ': ';
			color: var(--muted);
		}
	}
</style>
