<script lang="ts">
	// One title: a season × variant grid with state and Claim buttons, then the
	// full claim history with each claim's events.
	import {
		api,
		type EpisodeGroup,
		type GroupPart,
		type Qualifier,
		type TitleHistory,
		type Variant
	} from './api.ts';
	import BlockDialog from './BlockDialog.svelte';
	import BlockedBadge from './BlockedBadge.svelte';
	import ClaimDialog from './ClaimDialog.svelte';
	import CompletionNote from './CompletionNote.svelte';
	import Poster from './Poster.svelte';
	import { imdbPage, tmdbPage } from './tmdb.ts';
	import MemberName from './MemberName.svelte';
	import { reward, STATE_NAME } from './requests.ts';
	import TitleDiscussion from './TitleDiscussion.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import Select from './components/Select.svelte';
	import { session } from './session.svelte.ts';

	let { mediaType, tmdbId }: { mediaType: 'movie' | 'tv'; tmdbId: number } = $props();

	let data = $state<TitleHistory | null>(null);
	let variants = $state<Variant[]>([]);
	let qualifiers = $state<Qualifier[]>([]);
	let error = $state<string | null>(null);
	// The group may claim only movies or only seasons; hide Claim where disabled.
	let claimable = $state(true);
	let claimDialog: ClaimDialog;
	let blockDialog: BlockDialog;
	const isManager = $derived(session.info?.user?.role === 'manager');

	async function reload() {
		try {
			const [history, vs, group, qs] = await Promise.all([
				api.titleHistory(mediaType, tmdbId),
				api.variants(),
				api.group(),
				api.qualifiers()
			]);
			[data, variants, qualifiers] = [history, vs, qs];
			if (!otherVariant) otherVariant = vs[0]?.key ?? '';
			claimable = group.scopes.includes(mediaType === 'movie' ? 'movie' : 'season');
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	// Movies have one row (season null); series one row per season: TMDB's, plus
	// season numbers TMDB doesn't list that have a claim or a release.
	const seasonNumbers = $derived(data?.seasons.map((s) => s.season_number) ?? []);
	const unlisted = $derived(
		new Set(data?.seasons.filter((s) => !s.listed).map((s) => s.season_number) ?? [])
	);
	const listedCount = $derived(
		data?.seasons.filter((s) => s.listed && s.season_number > 0).length ?? 0
	);
	const rows = $derived<(number | null)[]>(
		mediaType === 'movie' ? [null] : seasonNumbers.filter((n) => n > 0)
	);
	const specials = $derived(mediaType === 'tv' && seasonNumbers.includes(0));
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

	// Qualified units (cut, extra; decision 0003) sit under their base variant:
	// a key minus its qualifier pairs is the base variant's key.
	const qualifierLabels = $derived(
		new Map(qualifiers.map((q) => [q.key, new Map(q.values.map((v) => [v.key, v.label]))]))
	);
	function splitKey(key: string) {
		const base: string[] = [];
		const extra: string[] = [];
		for (const pair of key.split('|')) {
			const [attr, value] = pair.split('=');
			const label = qualifierLabels.get(attr)?.get(value);
			if (qualifierLabels.has(attr)) extra.push(label ?? value);
			else base.push(pair);
		}
		return { base: base.join('|'), label: extra.join(' · ') };
	}
	function qualified(season: number | null, baseKey: string) {
		const keys = new Set(
			[
				...(data?.claims.filter((c) => c.state === 'active') ?? []),
				...(data?.releases ?? [])
			]
				.filter((x) => x.season_number === season && x.variant_key !== baseKey)
				.map((x) => x.variant_key)
				.filter((k) => splitKey(k).base === baseKey)
		);
		return [...keys].sort().map((key) => ({ key, label: splitKey(key).label, ...cell(season, key) }));
	}

	// Claim a season by number, e.g. one TMDB doesn't list (decision 0002). The
	// dialog shows what TMDB lists and asks for a confirmation.
	let otherSeason = $state<number | null>(null);
	let otherVariant = $state('');
	// Set when a part of a TMDB episode group filled in the number; cleared on edit.
	let otherFrom = $state<string | null>(null);
	let seasonInput = $state<HTMLInputElement>();
	function claimOther(event: SubmitEvent) {
		event.preventDefault();
		if (otherSeason === null || !otherVariant) return;
		claimDialog.open(
			{ media_type: 'tv', tmdb_id: tmdbId, season_number: otherSeason, variant_key: otherVariant },
			otherFrom ? `${scope(otherSeason)} (${otherFrom})` : scope(otherSeason)
		);
	}

	// TMDB's other season orders (episode groups). A member picks a part; its
	// position in the group becomes the season number, which they can still edit.
	const GROUP_TYPES: Record<number, string> = {
		1: 'original air date',
		2: 'absolute',
		3: 'DVD',
		4: 'digital',
		5: 'story arc',
		6: 'production',
		7: 'TV'
	};
	function episodeRange(p: GroupPart) {
		if (p.first_episode_number === null || p.last_episode_number === null) return 'no episodes';
		const ep = (s: number | null, e: number) => `S${s ?? '?'}E${e}`;
		const first = ep(p.first_season_number, p.first_episode_number);
		const last = ep(p.last_season_number, p.last_episode_number);
		return first === last ? first : `${first}–${last}`;
	}
	function usePart(group: EpisodeGroup, part: GroupPart) {
		if (part.part_order === null) return;
		otherSeason = part.part_order;
		otherFrom = `TMDB “${group.name ?? 'episode group'}”: ${part.name ?? ''} ${episodeRange(part)}`.trim();
		seasonInput?.focus();
		seasonInput?.scrollIntoView({ block: 'center' });
	}

	// Managers' blocks on new claims (docs/scope/blocked-titles.md). A whole-title
	// block covers every season; the title page lists it first.
	const wholeBlock = $derived(data?.blocks.find((b) => b.season_number === null) ?? null);
	const blockOf = (season: number | null) =>
		wholeBlock ?? data?.blocks.find((b) => b.season_number === season) ?? null;
	let blockNotice = $state<string | null>(null);
	let blockError = $state<string | null>(null);

	function openBlock(season: number | null = null, reason = '', editing = false) {
		if (!data) return;
		blockNotice = blockError = null;
		blockDialog.open({
			media_type: mediaType,
			tmdb_id: tmdbId,
			title: data.title ?? `TMDB ${tmdbId}`,
			// Editing keeps the block's own scope; a new block offers every season.
			seasons: editing || mediaType === 'movie' ? [] : [...(specials ? [0] : []), ...seasonNumbers.filter((n) => n > 0)],
			season_number: season,
			reason,
			editing
		});
	}
	function claimsStay(n: number) {
		if (!n) return 'Saved.';
		return n === 1
			? 'Saved. 1 active claim stays; release it on Claims if it should go.'
			: `Saved. ${n} active claims stay; release them on Claims if they should go.`;
	}
	async function blockSaved(activeClaims: number) {
		blockNotice = claimsStay(activeClaims);
		await reload();
	}
	async function unblock(id: number) {
		blockNotice = blockError = null;
		try {
			await api.deleteBlock(id);
			blockNotice = 'Unblocked.';
			await reload();
		} catch (e) {
			blockError = (e as Error).message;
		}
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
		<header class="title-head">
			<div class="poster-col">
				<Poster path={data.poster_path} sizes="(max-width: 36rem) 8rem, 12rem" priority="high" />
			</div>
			<div class="title-info">
				<h1>{data.title}</h1>
				{#if data.original_title && data.original_title !== data.title}
					<p class="original" lang="">{data.original_title}</p>
				{/if}
				<p class="muted">
					{[
						mediaType === 'movie' ? 'Movie' : 'Series',
						data.release_date?.slice(0, 4),
						mediaType === 'tv' && listedCount
							? `${listedCount} season${listedCount === 1 ? '' : 's'} on TMDB`
							: null,
						data.in_catalog ? null : 'not in the catalog any more'
					]
						.filter(Boolean)
						.join(' · ')}
				</p>
				<p class="links">
					<a href={tmdbPage(mediaType, tmdbId)} rel="noopener noreferrer" target="_blank">TMDB</a>
					{#if data.imdb_id}
						<a href={imdbPage(data.imdb_id)} rel="noopener noreferrer" target="_blank">IMDb</a>
					{/if}
					{#if isManager && data.in_catalog}
						<button type="button" class="small secondary" onclick={() => openBlock()}>Block claims…</button>
					{/if}
				</p>
			</div>
		</header>

		{#if data.blocks.length}
		<section class="title-blocks" aria-label="Blocked">
			<ul>
				{#each data.blocks as b (b.id)}
					<li>
						<strong>{b.season_number === null
							? 'Claims are blocked on this title.'
							: `${scope(b.season_number)} is blocked.`}</strong>
						{b.reason}
						{#if isManager}
							<span class="block-actions">
								<button type="button" class="small secondary"
									aria-label={`Edit the block on ${b.season_number === null ? 'this title' : scope(b.season_number)}`}
									onclick={() => openBlock(b.season_number, b.reason, true)}>Edit</button>
								<button type="button" class="small secondary"
									aria-label={`Unblock ${b.season_number === null ? 'this title' : scope(b.season_number)}`}
									onclick={() => unblock(b.id)}>Unblock</button>
							</span>
						{/if}
					</li>
				{/each}
			</ul>
		</section>
		{/if}
		<div aria-live="polite">
			{#if blockError}<p class="error">{blockError}</p>{:else if blockNotice}<p class="ok">{blockNotice}</p>{/if}
		</div>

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
							{@const blocked = blockOf(season)}
							<tr>
								<th scope="row">{scope(season)}{#if season !== null && unlisted.has(season)}<NotOnTmdb />{/if}{#if blocked && !wholeBlock}<BlockedBadge reason={blocked.reason} />{/if}</th>
								{#each variants as v (v.key)}
									{@const c = cell(season, v.key)}
									<td data-label={v.label}>
										{#if c.state === 'claimed'}
											<span class="muted">Claimed by <MemberName name={c.by ?? ''} /></span>
										{:else}
											<span class="state-{c.state}">{c.state === 'released' ? 'Released' : 'Needs work'}</span>
											{#if claimable && !blocked}<button type="button" class="small"
												aria-label={`Claim ${data.title}, ${scope(season)}, ${v.label}`}
												onclick={() =>
													claimDialog.open(
														{ media_type: mediaType, tmdb_id: tmdbId, season_number: season, variant_key: v.key },
														season === null ? null : scope(season)
													)}>Claim</button>{/if}
										{/if}
										{#each qualified(season, v.key) as q (q.key)}
											<div class="qualified">
												{q.label}:
												{#if q.state === 'claimed'}<span class="muted">claimed by <MemberName name={q.by ?? ''} /></span>
												{:else}<span class="state-released">released</span>{/if}
											</div>
										{/each}
									</td>
								{/each}
							</tr>
						{:else}
							<tr><td class="muted" colspan={variants.length + 1}>No seasons in the catalog.</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
			{#if mediaType === 'tv' && claimable && data.in_catalog && variants.length && !wholeBlock}
				<form class="other-season" onsubmit={claimOther} aria-labelledby="other-heading">
					<h3 id="other-heading">Claim another season</h3>
					<div class="field">
						<label for="other-season">Season</label>
						<input id="other-season" type="number" inputmode="numeric" min="0" max="9999" required
							bind:value={otherSeason} bind:this={seasonInput} oninput={() => (otherFrom = null)}
							aria-describedby="other-hint" />
					</div>
					<div class="field">
						<label for="other-variant">Variant</label>
						<Select id="other-variant" bind:value={otherVariant}
							options={variants.map((v) => ({ value: v.key, label: v.label }))} />
					</div>
					<button type="submit" class="secondary">Claim…</button>
					<p id="other-hint" class="subtle">
						{#if otherFrom}From {otherFrom}.{:else}For a season TMDB doesn't list, numbered the way releases
							number it (S02 of a show TMDB has as one long season). You confirm it in the next step.{/if}
					</p>
				</form>
			{/if}
			{#if mediaType === 'tv' && data.episode_groups.length}
				<details class="season-orders">
					<summary>Other season orders on TMDB ({data.episode_groups.length})</summary>
					<p class="subtle">
						TMDB's episode groups split this series in other ways. Releases often follow one of them.
						{#if claimable && data.in_catalog}Pick a part to fill in the season number above.{/if}
					</p>
					{#each data.episode_groups as g (g.id)}
						<h3>{g.name ?? 'Unnamed group'}{#if g.type && GROUP_TYPES[g.type]}<span class="muted"> · {GROUP_TYPES[g.type]}</span>{/if}</h3>
						<ul>
							{#each g.parts as p, i (i)}
								<li>
									<span>{p.name ?? `Part ${p.part_order ?? i + 1}`}</span>
									<span class="muted">· {episodeRange(p)}{#if p.episode_count} · {p.episode_count} ep{/if}{#if p.air_date} · {p.air_date.slice(0, 4)}{/if}</span>
									{#if claimable && data.in_catalog && variants.length && p.part_order !== null}
										<button type="button" class="small secondary" onclick={() => usePart(g, p)}
											aria-label={`Use ${g.name ?? 'group'}, ${p.name ?? 'part'} as season ${p.part_order}`}
											>Season {p.part_order}</button>
									{/if}
								</li>
							{/each}
						</ul>
					{/each}
				</details>
			{/if}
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
									<span class="muted">· <MemberName name={c.member} /> · {c.state} · claimed {date(c.created_at)}</span>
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

		{#if session.info?.forum_enabled}
			<TitleDiscussion {mediaType} {tmdbId} title={data.title ?? ''} />
		{/if}

		{#if data.requests.length}
			<section aria-labelledby="requests-heading">
				<h2 id="requests-heading">Requests</h2>
				<ul>
					{#each data.requests as r (r.id)}
						{@const bounty = reward(r.reward_amount, r.reward_unit)}
						<li>
							{scope(r.season_number)}{#if r.episode_number !== null} episode {r.episode_number}{/if} · {r.variant_label ??
								'any variant'} ·
							<span class="req-state req-{r.state}">{STATE_NAME[r.state]}</span>
							{#if bounty}<span class="muted">· {bounty}</span>{/if}
							{#if r.claimed_by}<span class="muted">· claimed by <MemberName name={r.claimed_by} /></span>{/if}
							{#if r.url}<span class="muted">·</span>
								<a href={r.url} rel="noopener noreferrer" target="_blank"
									>on {r.source_label}<span class="visually-hidden"> (opens the tracker)</span></a
								>{/if}
						</li>
					{/each}
				</ul>
			</section>
		{/if}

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
	<BlockDialog bind:this={blockDialog} onsaved={blockSaved} />
</main>

<style>
	.title-head {
		display: grid;
		grid-template-columns: clamp(7rem, 22vw, 12rem) 1fr;
		gap: var(--space-5);
		align-items: end;
		margin-block: var(--space-3) var(--space-5);
	}
	.title-info h1 {
		margin-block: 0 var(--space-1);
	}
	.title-info p {
		margin: 0 0 var(--space-1);
	}
	.original {
		color: var(--muted);
		font-style: italic;
	}
	.links {
		display: flex;
		gap: var(--space-3);
		font-size: var(--text-sm);
		font-weight: 600;
	}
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
		font-size: var(--text-lg);
	}
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
		margin-block-end: 0.5rem;
	}
	.other-season {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-3);
		align-items: end;
		margin-block-start: var(--space-4);
	}
	.other-season h3 {
		flex-basis: 100%;
		margin: 0;
		font-size: var(--text-base);
	}
	.other-season input {
		width: 7rem;
	}
	.other-season p {
		flex-basis: 100%;
		margin: 0;
		font-size: var(--text-sm);
	}
	.season-orders {
		margin-block-start: var(--space-4);
	}
	.season-orders summary {
		cursor: pointer;
		font-weight: 600;
	}
	.season-orders h3 {
		margin: var(--space-3) 0 var(--space-1);
		font-size: var(--text-base);
	}
	.season-orders ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.25rem;
	}
	.season-orders li {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		align-items: center;
	}
	.season-orders button.small {
		padding: 0.1rem 0.5rem;
		font-size: var(--text-sm);
	}
	td button.small {
		padding: 0.15rem 0.6rem;
		font-size: var(--text-sm);
		margin-inline-start: 0.5rem;
	}
	.req-open {
		color: var(--accent);
		font-weight: 600;
	}
	.req-filled {
		color: var(--muted);
	}
	.title-blocks {
		padding: var(--space-3) var(--space-4);
		border-left: 3px solid var(--danger);
		background: var(--surface);
	}
	.title-blocks ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: var(--space-2);
	}
	.block-actions {
		display: inline-flex;
		gap: var(--space-2);
		margin-inline-start: var(--space-2);
	}
	.links button.small,
	.block-actions button.small {
		padding: 0.1rem 0.5rem;
		font-size: var(--text-sm);
		font-weight: normal;
	}
	.qualified {
		font-size: var(--text-sm);
		margin-block-start: 0.2rem;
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
		font-size: var(--text-sm);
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
