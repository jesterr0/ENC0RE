<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// The group's releases, for every member: where each one was seen, and
	// "on X but not on Y yet". Filters live in the URL so a view can be shared.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type ReleaseItem, type ReleasePage } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import Poster from '#lib/Poster.svelte';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import Select from '#lib/components/Select.svelte';

	const PAGE_SIZE = 50;
	const FILTERS = ['q', 'media_type', 'variant_key', 'seen_on', 'not_seen_on'] as const;
	// Repeated, one `key=value` per qualifier; `key=` means "without one".
	const QUALIFIER = 'qualifier';

	const params = $derived(page.url.searchParams);
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));

	let result = $state<ReleasePage | null>(null);
	let error = $state<string | null>(null);
	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);

	// Links from before the review queue moved to /releases/review.
	$effect(() => {
		if (params.has('source') || params.has('status')) goto(`/releases/review?${params}`, { replace: true });
	});

	$effect(() => {
		if (params.has('source') || params.has('status')) return;
		const q = new URLSearchParams({ page: String(pageNumber), page_size: String(PAGE_SIZE) });
		for (const key of FILTERS) {
			const value = params.get(key);
			if (value) q.set(key, value);
		}
		for (const value of params.getAll(QUALIFIER)) q.append(QUALIFIER, value);
		let cancelled = false;
		api
			.releases(q)
			.then((r) => {
				if (!cancelled) {
					result = r;
					error = null;
				}
			})
			.catch((e) => {
				if (!cancelled) error = e.message;
			});
		return () => {
			cancelled = true;
		};
	});

	function applyFilters(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const next = new URLSearchParams();
		for (const [key, value] of form) if (String(value).trim() !== '') next.append(key, String(value).trim());
		goto(`?${next}`);
	}

	function gotoPage(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		goto(`?${next}`);
	}

	/** One badge per source; a source can have seen the release more than once.
	 * Struck through when that source withdrew every one of its sightings. */
	function bySource(r: ReleaseItem) {
		const out = new Map<
			string,
			{ label: string; urls: string[]; count: number; first: string; withdrawn: boolean }
		>();
		for (const s of r.seen_on) {
			const entry = out.get(s.source) ?? {
				label: s.source_label,
				urls: [],
				count: 0,
				first: s.published_at,
				withdrawn: true
			};
			entry.count += 1;
			entry.withdrawn &&= s.withdrawn;
			if (s.url) entry.urls.push(s.url);
			out.set(s.source, entry);
		}
		return [...out.entries()].map(([source, e]) => ({ source, ...e }));
	}

	const badgeTitle = (s: { label: string; first: string; withdrawn: boolean }) =>
		s.withdrawn ? `Withdrawn from ${s.label}` : `Seen on ${s.label} ${dateTime(s.first)}`;

	/** The URL's choice for one qualifier: '' (any), `key=` (none) or `key=value`. */
	const chosen = (key: string) => params.getAll(QUALIFIER).find((v) => v.startsWith(`${key}=`)) ?? '';

	const sourceOptions = $derived([
		{ value: '', label: 'Any' },
		...(result?.sources ?? []).map((s) => ({ value: s.name, label: s.label }))
	]);
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	<form class="filters card" onsubmit={applyFilters} role="search" aria-label="Filter releases">
		<div class="field grow">
			<label for="q">Title or release name</label>
			<input id="q" name="q" type="search" value={params.get('q') ?? ''} maxlength="100" autocomplete="off" />
		</div>
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={params.get('media_type') ?? ''} options={[
				{ value: '', label: 'Any' },
				{ value: 'movie', label: 'Movies' },
				{ value: 'tv', label: 'Seasons' }
			]} />
		</div>
		<div class="field">
			<label for="variant_key">Variant</label>
			<Select id="variant_key" name="variant_key" value={params.get('variant_key') ?? ''} options={[
				{ value: '', label: 'Any' },
				...(result?.variants ?? []).map((v) => ({ value: v.key, label: v.label }))
			]} />
		</div>
		{#each result?.qualifiers ?? [] as qual (qual.key)}
			<div class="field">
				<label for={`qualifier-${qual.key}`}>{qual.label}</label>
				<Select id={`qualifier-${qual.key}`} name={QUALIFIER} value={chosen(qual.key)} options={[
					{ value: '', label: 'Any' },
					{ value: `${qual.key}=`, label: 'None' },
					...qual.values.map((v) => ({ value: `${qual.key}=${v.key}`, label: v.label }))
				]} />
			</div>
		{/each}
		<div class="field">
			<label for="seen_on">Seen on</label>
			<Select id="seen_on" name="seen_on" value={params.get('seen_on') ?? ''} options={sourceOptions} />
		</div>
		<div class="field">
			<label for="not_seen_on">Not seen on</label>
			<Select id="not_seen_on" name="not_seen_on" value={params.get('not_seen_on') ?? ''} options={sourceOptions} />
		</div>
		<button type="submit">Apply</button>
	</form>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if result}
		<p class="muted result-count">{result.total.toLocaleString()} release{result.total === 1 ? '' : 's'}</p>
		<ul class="list">
			{#each result.items as r (r.id)}
				<li class="card release">
					<a class="thumb" href={`/title/${r.media_type}/${r.tmdb_id}`} tabindex="-1" aria-hidden="true">
						<Poster path={r.poster_path} sizes="3rem" />
					</a>
					<div class="body">
						<div>
							<a href={`/title/${r.media_type}/${r.tmdb_id}`}><strong>{r.title}</strong></a>
							<span class="muted">
								· {r.media_type === 'movie' ? 'Movie' : `Season ${r.season_number}`} · {r.variant_label}
							</span>
						</div>
						{#if r.name}<code class="name">{r.name}</code>{/if}
						<div class="seen small">
							<Hint text={dateTime(r.published_at ?? r.first_seen_at)}><span class="muted">
								{ago(r.published_at ?? r.first_seen_at)}
							</span></Hint>
							{#each bySource(r) as s (s.source)}
								{#if s.urls.length}
									<Hint text={badgeTitle(s)}>{#snippet trigger(props)}<a {...props} class="badge" class:withdrawn={s.withdrawn} href={s.urls[0]} rel="noopener noreferrer"
										target="_blank"
										>{s.label}{#if s.count > 1} ×{s.count}{/if}{#if s.withdrawn}<span class="visually-hidden"> (withdrawn)</span>{/if}</a>{/snippet}</Hint>
								{:else}
									<Hint text={badgeTitle(s)}><span class="badge" class:withdrawn={s.withdrawn}
										>{s.label}{#if s.count > 1} ×{s.count}{/if}{#if s.withdrawn}<span class="visually-hidden"> (withdrawn)</span>{/if}</span></Hint>
								{/if}
							{/each}
						</div>
					</div>
				</li>
			{:else}
				<li class="muted">No releases match.</li>
			{/each}
		</ul>
		{#if totalPages > 1}
			<nav class="pager" aria-label="Pagination">
				<button class="secondary" disabled={pageNumber <= 1} onclick={() => gotoPage(pageNumber - 1)}>Previous</button>
				<span>Page {result.page} of {totalPages}</span>
				<button class="secondary" disabled={pageNumber >= totalPages} onclick={() => gotoPage(pageNumber + 1)}>Next</button>
			</nav>
		{/if}
	{/if}
</main>

<style>
	@layer components {
		main {
			display: grid;
			gap: 1rem;
		}
		.result-count {
			margin: 0;
		}
		h1 {
			margin-block-end: 0;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
			padding: 1rem;
		}
		.grow {
			flex: 1;
			min-width: 14rem;
		}
		.list {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.5rem;
		}
		.release {
			display: flex;
			gap: 0.9rem;
			align-items: start;
		}
		.thumb {
			flex: none;
			width: 3rem;
		}
		.body {
			display: grid;
			gap: 0.3rem;
			min-width: 0;
		}
		.name {
			font-size: var(--text-sm);
			overflow-wrap: anywhere;
		}
		.small {
			font-size: var(--text-sm);
		}
		.seen {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
		}
		.badge {
			font-size: var(--text-xs);
			padding: 0.05rem 0.55rem;
			border: 1px solid var(--border);
			border-radius: 999px;
			white-space: nowrap;
			text-decoration: none;
		}
		a.badge:hover {
			border-color: var(--accent);
		}
		.badge.withdrawn {
			text-decoration: line-through;
			color: var(--muted, inherit);
			border-style: dashed;
		}
		.pager {
			display: flex;
			gap: 1rem;
			align-items: center;
			justify-content: center;
		}
	}
</style>
