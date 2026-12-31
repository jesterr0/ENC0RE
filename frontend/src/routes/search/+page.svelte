<script lang="ts">
	// Full title search results (?q=), up to 50, best first, each with its claim
	// state and a Claim button. The header's search box lands here on Enter.
	// Stable hooks for custom CSS (docs/operating/theming.md): .search-page, .search-hit.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type SearchHit } from '#lib/api.ts';
	import ClaimDialog from '#lib/ClaimDialog.svelte';
	import Poster from '#lib/Poster.svelte';
	import ReleaseNames from '#lib/ReleaseNames.svelte';
	import { releaseLine, seasonShort } from '#lib/releases.ts';
	import SeenBadges from '#lib/SeenBadges.svelte';

	const LIMIT = 50;

	const q = $derived(page.url.searchParams.get('q')?.trim() ?? '');
	let draft = $state('');
	let hits = $state<SearchHit[] | null>(null);
	let error = $state<string | null>(null);
	let scopes = $state<string[]>([]);
	let sources = $state<{ name: string; label: string }[]>([]);
	let claimDialog: ClaimDialog;

	$effect(() => {
		draft = q;
	});

	$effect(() => {
		api.cachedGroup().then(
			(g) => (scopes = g.scopes),
			() => {}
		);
	});

	// The group's sources, so a release shows every tracker it is and isn't on.
	$effect(() => {
		api.releases(new URLSearchParams({ page_size: '1' })).then(
			(r) => (sources = r.sources),
			() => {}
		);
	});

	async function load(text: string) {
		error = null;
		if (!text) {
			hits = [];
			return;
		}
		hits = null;
		try {
			hits = await api.search(text, LIMIT, undefined, true);
		} catch (e) {
			error = (e as Error).message;
			hits = [];
		}
	}

	$effect(() => {
		load(q);
	});

	function submit(e: SubmitEvent) {
		e.preventDefault();
		const text = draft.trim();
		goto(text ? `/search?q=${encodeURIComponent(text)}` : '/search');
	}

	const year = (h: SearchHit) => h.release_date?.slice(0, 4) ?? '';
	const canClaim = (h: SearchHit) =>
		!h.blocked && scopes.includes(h.media_type === 'movie' ? 'movie' : 'season');

	function details(h: SearchHit): string {
		return [
			h.media_type === 'movie' ? 'Movie' : 'Series',
			year(h),
			h.season_count ? `${h.season_count} season${h.season_count === 1 ? '' : 's'}` : null
		]
			.filter(Boolean)
			.join(' · ');
	}
</script>

<svelte:head><title>{q ? `${q} · Search` : 'Search'}</title></svelte:head>

<main class="search-page">
	<h1>Search titles</h1>
	<form role="search" onsubmit={submit}>
		<label for="search-q" class="visually-hidden">Title, TMDB link or IMDb ID</label>
		<input id="search-q" type="search" bind:value={draft} placeholder="Title, TMDB link or IMDb ID"
			autocomplete="off" spellcheck="false" enterkeyhint="search" />
		<button type="submit">Search</button>
	</form>
	<p class="subtle hint">
		Add a year to narrow (“Dune 2021”). Punctuation and accents don't matter (“spiderman”, “amelie”).
	</p>

	<div aria-live="polite">
		{#if error}
			<p class="error">{error}</p>
		{:else if hits === null}
			<p class="muted">Searching…</p>
		{:else if q && !hits.length}
			<p class="muted">No titles match “{q}”.</p>
		{:else if hits.length}
			<p class="muted count">
				{hits.length === LIMIT ? `The best ${LIMIT} matches` : `${hits.length} title${hits.length === 1 ? '' : 's'}`}
			</p>
		{/if}
	</div>

	{#if hits?.length}
		<ul class="results">
			{#each hits as h (`${h.media_type}/${h.tmdb_id}`)}
				{@const href = `/title/${h.media_type}/${h.tmdb_id}`}
				<li class="search-hit">
					<a class="poster" {href} tabindex="-1" aria-hidden="true">
						<Poster path={h.poster_path} sizes="3.5rem" />
					</a>
					<div class="body">
						<a class="name" {href}>{h.title ?? `TMDB ${h.tmdb_id}`}</a>
						{#if h.original_title && h.original_title !== h.title}
							<span class="original" lang="">{h.original_title}</span>
						{/if}
						<span class="muted meta">{details(h)}</span>
						<span class="state">
							{#if h.blocked}<span class="blocked">Claims blocked</span>{/if}
							{#if h.active_claims}<span>{h.active_claims} claimed</span>{/if}
							{#if h.releases}<span>{h.releases} released</span>{/if}
						</span>
					</div>
					{#if h.release_list.length}
						<ul class="releases" aria-label="Releases">
							{#each h.release_list as r (r.id)}
								<li>
									<span class="rname">
										{#if r.season_number !== null}<span class="muted">{seasonShort(r.season_number)} ·</span>{/if}
										<strong class="release-line">{releaseLine(r)}</strong>
									</span>
									<SeenBadges {sources} seen={r.seen_on} />
									<ReleaseNames seen={r.seen_on} name={r.name} />
								</li>
							{/each}
							{#if h.releases > h.release_list.length}
								<li class="muted more"><a href={href}>All {h.releases} releases</a></li>
							{/if}
						</ul>
					{/if}
					{#if canClaim(h)}
						<button type="button" class="secondary small claim"
							aria-label={`Claim ${h.title ?? `TMDB ${h.tmdb_id}`}${year(h) ? ` (${year(h)})` : ''}`}
							onclick={() => claimDialog.open({ media_type: h.media_type, tmdb_id: h.tmdb_id, season_number: null, variant_key: '' })}
							>Claim</button>
					{/if}
				</li>
			{/each}
		</ul>
	{/if}
	<ClaimDialog bind:this={claimDialog} onclaimed={() => load(q)} />
</main>

<style>
	@layer components {
		main {
			display: grid;
			gap: var(--space-3);
		}
		h1 {
			margin: 0;
		}
		form {
			display: flex;
			gap: var(--space-2);
		}
		form input {
			flex: 1;
			min-inline-size: 0;
		}
		.hint,
		.count {
			margin: 0;
			font-size: var(--text-sm);
		}
		.results {
			list-style: none;
			margin: 0;
			padding: 0;
			display: grid;
			gap: var(--space-2);
		}
		.search-hit {
			display: grid;
			grid-template-columns: 3.5rem 1fr auto;
			grid-template-areas: 'poster body claim' '. releases releases';
			gap: var(--space-3);
			align-items: center;
			padding: var(--space-2);
			border: 1px solid var(--border);
			border-radius: var(--radius-sm);
			background: var(--surface);
		}
		.poster {
			grid-area: poster;
			display: block;
		}
		.releases {
			grid-area: releases;
			list-style: none;
			margin: 0;
			padding: 0;
			display: grid;
			gap: var(--space-3);
		}
		.releases li {
			display: grid;
			gap: 0.3rem;
			justify-items: start;
		}
		.rname {
			font-size: var(--text-sm);
			overflow-wrap: anywhere;
			min-inline-size: 0;
		}
		.more {
			font-size: var(--text-sm);
		}
		.body {
			grid-area: body;
			display: grid;
			gap: 0.1rem;
			min-inline-size: 0;
		}
		.name {
			font-weight: 600;
		}
		.original {
			color: var(--muted);
			font-style: italic;
			font-size: var(--text-sm);
		}
		.meta,
		.state {
			font-size: var(--text-sm);
		}
		.state {
			display: flex;
			flex-wrap: wrap;
			gap: 0 var(--space-2);
			color: var(--muted);
		}
		.state:empty {
			display: none;
		}
		.blocked {
			color: var(--danger);
		}
		.claim {
			grid-area: claim;
			padding: 0.2rem 0.75rem;
		}
	}
</style>
