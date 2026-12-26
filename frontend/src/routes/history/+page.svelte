<script lang="ts">
	import PublicLabel from '#lib/components/PublicLabel.svelte';
	import { timestampDate } from '#lib/format.ts';
	import CompletionNote from '#lib/CompletionNote.svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type HistoryPage } from '#lib/api.ts';
	import Select from '#lib/components/Select.svelte';
	import MemberName from '#lib/MemberName.svelte';
	import ClaimPoster from '#lib/ClaimPoster.svelte';

	const PAGE_SIZE = 50;
	const STATES = ['active', 'completed', 'canceled', 'expired'] as const;

	const params = $derived(page.url.searchParams);
	const everyone = $derived(params.get('everyone') === 'true');
	const member = $derived(params.get('member') ?? '');
	const stateFilter = $derived(params.get('state') ?? '');
	const query = $derived(params.get('q') ?? '');
	const mediaType = $derived(params.get('media_type') ?? '');
	const sort = $derived(params.get('sort') ?? 'newest');
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));

	let result = $state<HistoryPage | null>(null);
	let error = $state<string | null>(null);
	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);

	$effect(() => {
		const q = new URLSearchParams({ page: String(pageNumber), page_size: String(PAGE_SIZE) });
		if (member) q.set('member', member);
		else if (everyone) q.set('everyone', 'true');
		if (stateFilter) q.set('state', stateFilter);
		if (query) q.set('q', query);
		if (mediaType) q.set('media_type', mediaType);
		if (sort !== 'newest') q.set('sort', sort);
		let cancelled = false;
		api
			.history(q)
			.then((r) => {
				if (!cancelled) result = r;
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
		for (const [key, value] of form) if (value !== '') next.set(key, String(value));
		goto(`?${next}`, { reset: false });
	}

	function gotoPage(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		goto(`?${next}`);
	}

	const date = (v: string | null) => (v ? timestampDate(v) : '');
</script>

<main>
	<h1>History</h1>
	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="everyone">Whose</label>
			<Select id="everyone" name="everyone" value={everyone ? 'true' : ''} options={[
				{ value: '', label: 'Mine' },
				{ value: 'true', label: 'Everyone' }
			]} />
		</div>
		<div class="field">
			<label for="q">Title</label>
			<input id="q" name="q" type="search" value={query} autocomplete="off" placeholder="Search" maxlength="100" />
		</div>
		<div class="field">
			<label for="member">Member</label>
			<input id="member" name="member" value={member} autocomplete="off" placeholder="Any"
				autocapitalize="none" spellcheck="false" />
		</div>
		<div class="field">
			<label for="state">State</label>
			<Select id="state" name="state" value={stateFilter} options={[
				{ value: '', label: 'Any' },
				...STATES.map((s) => ({ value: s, label: s[0].toUpperCase() + s.slice(1) }))
			]} />
		</div>
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={mediaType} options={[
				{ value: '', label: 'Any' },
				{ value: 'movie', label: 'Movies' },
				{ value: 'tv', label: 'Seasons' }
			]} />
		</div>
		<div class="field">
			<label for="sort">Order by</label>
			<Select id="sort" name="sort" value={sort} options={[
				{ value: 'newest', label: 'Newest claimed' },
				{ value: 'oldest', label: 'Oldest claimed' },
				{ value: 'closed', label: 'Recently closed' },
				{ value: 'title', label: 'Title A–Z' }
			]} />
		</div>
		<button type="submit">Apply</button>
	</form>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if result}
		<p class="muted">{result.total.toLocaleString()} claim{result.total === 1 ? '' : 's'}</p>
		<ul class="list">
			{#each result.items as c (c.id)}
				<li class="card">
					<div class="claim">
						<ClaimPoster path={c.poster_path} />
						<div>
							<a href={`/title/${c.media_type}/${c.tmdb_id}`}><strong>{c.title}{#if c.media_type === 'movie' && c.year}{` (${c.year})`}{/if}</strong></a>
							<span class="muted">
								· {c.media_type === 'movie' ? 'Movie' : `Season ${c.season_number}`} · {c.variant_label}
							</span>
							<PublicLabel label={c.public_label} />
							<div class="muted small">
								{#if everyone || member}<MemberName name={c.member} />{' · '}{/if}Claimed {date(c.created_at)}
								{#if c.closed_at}· {c.state} {date(c.closed_at)}{/if}
								{#if c.close_reason}· “{c.close_reason}”{/if}
							</div>
							{#if c.completion}
								<div class="small"><CompletionNote completion={c.completion} /></div>
							{/if}
							{#if c.notes}
								<div class="small notes"><span class="muted">Your notes:</span> {c.notes}</div>
							{/if}
						</div>
					</div>
					<span class="badge state-{c.state}">{c.state}</span>
				</li>
			{:else}
				<li class="muted">No claims match.</li>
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
		.notes {
			white-space: pre-line;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
			padding: 1rem;
			margin-block-end: 1rem;
		}
		.list {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.5rem;
		}
		.list li.card {
			display: flex;
			justify-content: space-between;
			align-items: center;
			gap: 1rem;
		}
		.claim {
			display: flex;
			align-items: center;
			gap: var(--space-3);
			min-inline-size: 0;
		}
		.small {
			font-size: var(--text-sm);
		}
		.badge {
			font-size: var(--text-xs);
			padding: 0.1rem 0.55rem;
			border: 1px solid var(--border);
			border-radius: 999px;
			white-space: nowrap;
		}
		.state-active {
			color: var(--accent);
			border-color: var(--accent);
		}
		.pager {
			display: flex;
			gap: 1rem;
			align-items: center;
			justify-content: center;
			margin-block: 1rem;
		}
	}
</style>
