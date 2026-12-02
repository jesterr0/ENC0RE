<script lang="ts">
	// One title: a season × variant grid with state and Claim buttons, then the
	// full claim history with each claim's events.
	import { api, type TitleHistory, type Variant } from './api.ts';
	import ClaimDialog from './ClaimDialog.svelte';
	import CompletionNote from './CompletionNote.svelte';

	let { mediaType, tmdbId }: { mediaType: 'movie' | 'tv'; tmdbId: number } = $props();

	let data = $state<TitleHistory | null>(null);
	let variants = $state<Variant[]>([]);
	let error = $state<string | null>(null);
	// The group may claim only movies or only seasons; hide Claim where disabled.
	let claimable = $state(true);
	let claimDialog: ClaimDialog;

	async function reload() {
		try {
			const [history, vs, group] = await Promise.all([
				api.titleHistory(mediaType, tmdbId),
				api.variants(),
				api.group()
			]);
			[data, variants] = [history, vs];
			claimable = group.scopes.includes(mediaType === 'movie' ? 'movie' : 'season');
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	// Movies have one row (season null); series one row per catalog season.
	const rows = $derived<(number | null)[]>(
		mediaType === 'movie' ? [null] : (data?.seasons.filter((n) => n > 0) ?? [])
	);
	const specials = $derived(mediaType === 'tv' && !!data?.seasons.includes(0));
	let showSpecials = $state(false);
	const visibleRows = $derived(showSpecials ? [0, ...rows] : rows);

	function cell(season: number | null, variantKey: string) {
		const owner = data?.claims.find(
			(c) => c.state === 'active' && c.season_number === season && c.variant_key === variantKey
		);
		if (owner) return { state: 'claimed' as const, by: owner.member };
		const released = data?.releases.some(
			(r) => r.season_number === season && r.variant_key === variantKey
		);
		return { state: released ? ('released' as const) : ('open' as const), by: null };
	}

	const date = (v: string | null) => (v ? new Date(v).toLocaleDateString() : '');
	const scope = (season: number | null) =>
		season === null ? 'Movie' : season === 0 ? 'Specials' : `Season ${season}`;
</script>

<main>
	{#if error}
		<p class="error" role="alert">{error}</p>
	{:else if !data}
		<p class="muted">Loading…</p>
	{:else}
		<h1>{data.title}</h1>
		<p class="muted">
			{mediaType === 'movie' ? 'Movie' : 'Series'} · TMDb {tmdbId}
			{#if mediaType === 'tv' && data.seasons.length === 0}· not in the catalog any more{/if}
		</p>

		{#if !claimable}
			<p class="muted">This group does not claim {mediaType === 'movie' ? 'movies' : 'seasons'}.</p>
		{/if}
		<section aria-labelledby="work-heading">
			<h2 id="work-heading">{mediaType === 'movie' ? 'Variants' : 'Seasons'}</h2>
			{#if specials}
				<label class="inline"><input type="checkbox" bind:checked={showSpecials} /> Show specials</label>
			{/if}
			<!-- Focusable so keyboard users can scroll a wide grid (responsive-table guide). -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="work-heading">
				<table>
					<thead>
						<tr>
							<th scope="col">{mediaType === 'movie' ? 'Scope' : 'Season'}</th>
							{#each variants as v (v.key)}<th scope="col">{v.label}</th>{/each}
						</tr>
					</thead>
					<tbody>
						{#each visibleRows as season (season)}
							<tr>
								<th scope="row">{scope(season)}</th>
								{#each variants as v (v.key)}
									{@const c = cell(season, v.key)}
									<td data-label={v.label}>
										{#if c.state === 'claimed'}
											<span class="muted">Claimed by {c.by}</span>
										{:else}
											<span class="state-{c.state}">{c.state === 'released' ? 'Released' : 'Needs work'}</span>
											{#if claimable}<button type="button" class="small"
												aria-label={`Claim ${data.title}, ${scope(season)}, ${v.label}`}
												onclick={() =>
													claimDialog.open(
														{ media_type: mediaType, tmdb_id: tmdbId, season_number: season, variant_key: v.key },
														season === null ? null : scope(season)
													)}>Claim</button>{/if}
										{/if}
									</td>
								{/each}
							</tr>
						{:else}
							<tr><td class="muted" colspan={variants.length + 1}>No seasons in the catalog.</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		</section>

		<section aria-labelledby="history-heading">
			<h2 id="history-heading">Claim history</h2>
			{#if data.claims.length === 0}
				<p class="muted">Nobody has claimed this yet.</p>
			{:else}
				<ul class="list">
					{#each data.claims as c (c.id)}
						<li class="card">
							<details>
								<summary>
									<strong>{scope(c.season_number)} · {c.variant_label}</strong>
									<span class="muted">· {c.member} · {c.state} · claimed {date(c.created_at)}</span>
								</summary>
								<ol class="events">
									{#each c.events as e, i (i)}
										<li>
											{date(e.at)} · {e.kind}{#if e.actor} by {e.actor}{/if}
											{#if e.reason}· “{e.reason}”{/if}
											{#if e.expires_at && (e.kind === 'created' || e.kind === 'renewed' || e.kind === 'extended')}
												<span class="muted">· expires {date(e.expires_at)}</span>
											{/if}
										</li>
									{/each}
								</ol>
								{#if c.completion}<p><CompletionNote completion={c.completion} /></p>{/if}
							</details>
						</li>
					{/each}
				</ul>
			{/if}
		</section>

		{#if data.releases.length}
			<section aria-labelledby="releases-heading">
				<h2 id="releases-heading">Releases</h2>
				<ul>
					{#each data.releases as r (r.id)}
						<li>{scope(r.season_number)} · {r.variant_label} · {#if r.name}<code>{r.name}</code>{:else}{r.title}{/if}
							<span class="muted">· seen {date(r.first_seen_at)}</span></li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}
	<ClaimDialog bind:this={claimDialog} onclaimed={reload} />
</main>

<style>
	main {
		max-width: 60rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 3rem;
		display: grid;
		gap: 1rem;
	}
	h1 {
		margin-block-end: 0;
	}
	h2 {
		font-size: 1.15rem;
	}
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
		margin-block-end: 0.5rem;
	}
	.table-wrapper {
		overflow: auto;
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
		padding: 0.5rem 0.8rem;
		border-bottom: 1px solid var(--border);
	}
	thead th {
		font-size: 0.85rem;
		color: var(--muted);
	}
	td button.small {
		padding: 0.15rem 0.6rem;
		font-size: 0.85rem;
		margin-inline-start: 0.5rem;
	}
	.state-open {
		color: var(--accent);
		font-weight: 600;
	}
	.state-released {
		color: var(--muted);
	}
	.list {
		list-style: none;
		padding: 0;
		margin: 0;
		display: grid;
		gap: 0.5rem;
	}
	summary {
		cursor: pointer;
	}
	.events {
		margin: 0.5rem 0 0;
		padding-left: 1.25rem;
		font-size: 0.9rem;
	}
	@container (width < 520px) {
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
