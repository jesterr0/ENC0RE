<script lang="ts">
	import PublicLabel from '#lib/components/PublicLabel.svelte';
	import { calendarDate, timestampDate } from '#lib/format.ts';
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// One title: its details, what is claimed and released (every season), a
	// Claim button (claims always go through ClaimDialog, the only place a season
	// is picked), then the full claim history with each claim's events. Owners
	// edit and delete their claims here; managers anyone's.
	import {
		api,
		type EpisodeGroup,
		type GroupPart,
		type ClaimInfo,
		type TitleHistory,
		type Variant
	} from './api.ts';
	import BlockDialog from './BlockDialog.svelte';
	import ClaimDeleteDialog from './ClaimDeleteDialog.svelte';
	import ClaimDialog from './ClaimDialog.svelte';
	import CompletionNote from './CompletionNote.svelte';
	import CopyButton from './CopyButton.svelte';
	import ExternalId from './ExternalId.svelte';
	import Poster from './Poster.svelte';
	import { imdbPage, tmdbPage } from './tmdb.ts';
	import MemberName from './MemberName.svelte';
	import { reward, STATE_NAME } from './requests.ts';
	import TitleDiscussion from './TitleDiscussion.svelte';
	import NotOnTmdb from './NotOnTmdb.svelte';
	import { session } from './session.svelte.ts';
	import SeenBadges from './SeenBadges.svelte';

	let { mediaType, tmdbId }: { mediaType: 'movie' | 'tv'; tmdbId: number } = $props();

	let data = $state<TitleHistory | null>(null);
	let variants = $state<Variant[]>([]);
	let error = $state<string | null>(null);
	// The group may claim only movies or only seasons; hide Claim where disabled.
	let claimable = $state(true);
	let claimDialog: ClaimDialog;
	let deleteDialog: ClaimDeleteDialog;
	let blockDialog: BlockDialog;
	let sources = $state<{ name: string; label: string }[]>([]);
	const isManager = $derived(isStaff(session.info?.user?.role));
	const me = $derived(session.info?.user?.username);
	// Owners change their own active claims; managers anyone's (the API decides too).
	const canEdit = (c: ClaimInfo) => c.state === 'active' && (c.member === me || isManager);
	const canDelete = (c: ClaimInfo) =>
		c.state === 'completed' ? isAdmin(session.info?.user?.role) : isManager || c.member === me;

	async function reload() {
		try {
			const [history, vs, group] = await Promise.all([
				api.titleHistory(mediaType, tmdbId),
				api.variants(),
				api.cachedGroup()
			]);
			[data, variants] = [history, vs];
			api.releases(new URLSearchParams({ page_size: '1' })).then((r) => (sources = r.sources), () => {});
			claimable = group.scopes.includes(mediaType === 'movie' ? 'movie' : 'season');
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	const seasonNumbers = $derived(data?.seasons.map((s) => s.season_number) ?? []);
	const specials = $derived(mediaType === 'tv' && seasonNumbers.includes(0));
	const unlisted = $derived(
		new Set(data?.seasons.filter((s) => !s.listed).map((s) => s.season_number) ?? [])
	);
	const listedCount = $derived(
		data?.seasons.filter((s) => s.listed && s.season_number > 0).length ?? 0
	);
	// No season picker on the page: the lists cover every season, in season order
	// with specials last; the claim dialog is where a season is chosen.
	const order = (n: number | null) => (n === null ? -1 : n === 0 ? 1e9 : n);
	const taken = $derived(
		(data?.claims ?? [])
			.filter((c) => c.state === 'active')
			.sort((a, b) => order(a.season_number) - order(b.season_number))
	);
	const released = $derived(
		[
			...new Map(
				(data?.releases ?? []).map((r) => [
					`${r.season_number}|${r.variant_key}`,
					{ season_number: r.season_number, label: r.variant_label }
				])
			).values()
		].sort((a, b) => order(a.season_number) - order(b.season_number))
	);

	// Every claim goes through the dialog, which picks the season (including a
	// number TMDB doesn't list, decision 0002). `seasonNumber` preselects one.
	function openClaim(seasonNumber: number | null = null, source: string | null = null) {
		claimDialog.open(
			{ media_type: mediaType, tmdb_id: tmdbId, season_number: seasonNumber, variant_key: '' },
			{ source }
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
		if (part.part_order === null || !Number.isInteger(part.part_order)) return;
		openClaim(
			part.part_order,
			`TMDB “${group.name ?? 'episode group'}”: ${part.name ?? ''} ${episodeRange(part)}`.trim()
		);
	}

	// Managers' blocks on new claims (docs/scope/blocked-titles.md). A whole-title
	// block covers every season; the title page lists it first.
	const wholeBlock = $derived(data?.blocks.find((b) => b.season_number === null) ?? null);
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

	/** 135 → "2h 15m". */
	const duration = (minutes: number) =>
		minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ''}`;
	const date = (v: string | null) => (v ? timestampDate(v) : '');
	/** A calendar date ("2011-09-20") in the reader's format, without a time-zone shift. */
	function day(v: string | null) {
		if (!v) return null;
		return calendarDate(v, { dateStyle: 'medium' });
	}
	/** "en" → "English", "US" → "United States"; the code itself if the browser doesn't know it. */
	function displayName(code: string, type: 'language' | 'region') {
		try {
			return new Intl.DisplayNames(undefined, { type }).of(type === 'region' ? code.toUpperCase() : code) ?? code;
		} catch {
			return code;
		}
	}

	const year = $derived(data?.release_date?.slice(0, 4) ?? '');
	// What the copy button next to the title copies: "New Girl (2011)".
	const nameWithYear = $derived(`${data?.title ?? ''}${year ? ` (${year})` : ''}`);
	// Series: the years it ran ("2011–2018"), or "2011–" while it still airs.
	const span = $derived.by(() => {
		if (!data || mediaType === 'movie' || !year) return null;
		const last = data.last_air_date?.slice(0, 4);
		const ongoing = data.status === 'Returning Series' || data.status === 'In Production';
		if (ongoing) return `${year}–`;
		return last && last !== year ? `${year}–${last}` : year;
	});
	// The details list under the overview: [term, value], only what's known.
	const facts = $derived.by((): [string, string][] => {
		if (!data) return [];
		const tv = mediaType === 'tv';
		const rows: [string, string | null][] = [
			[tv ? 'First aired' : 'Released', day(data.release_date)],
			[tv ? 'Last aired' : '', tv ? day(data.last_air_date) : null],
			['Status', data.status],
			[tv ? 'Type' : '', tv ? data.series_type : null],
			['Language', data.original_language ? displayName(data.original_language, 'language') : null],
			[
				data.origin_countries.length > 1 ? 'Countries' : 'Country',
				data.origin_countries.map((c) => displayName(c, 'region')).join(', ') || null
			],
			['Seasons', tv && listedCount ? String(listedCount) : null],
			['Episodes', data.episode_count ? data.episode_count.toLocaleString() : null],
			['Runtime', data.runtime ? duration(data.runtime) : null],
			[
				'TMDB rating',
				data.vote_average && data.vote_count
					? `${Math.round(data.vote_average * 10)}% · ${data.vote_count.toLocaleString()} votes`
					: null
			],
			['Popularity', data.popularity ? Math.round(data.popularity).toLocaleString() : null]
		];
		return rows.filter((r): r is [string, string] => Boolean(r[0] && r[1]));
	});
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
				<div class="title-line">
					<h1>{data.title}{#if year}{' '}<span class="year">({year})</span>{/if}</h1>
					<CopyButton text={nameWithYear} label={`Copy “${nameWithYear}”`} />
				</div>
				{#if data.original_title && data.original_title !== data.title}
					<p class="original" lang={data.original_language ?? ''}>{data.original_title}</p>
				{/if}
				<p class="muted meta">
					{[
						mediaType === 'movie' ? 'Movie' : (data.series_type ?? 'Series'),
						span,
						data.runtime ? duration(data.runtime) : null,
						data.in_catalog ? null : 'not in the catalog any more'
					]
						.filter(Boolean)
						.join(' · ')}
					{#if data.vote_average && data.vote_count}
						<Hint text={`${data.vote_count.toLocaleString()} votes on TMDB`}><span class="rating"
							>· <span aria-hidden="true">★</span> {data.vote_average.toFixed(1)}<span class="visually-hidden">
								out of 10 on TMDB</span
							></span></Hint
						>
					{/if}
				</p>
				{#if data.genres.length}
					<ul class="genres" aria-label="Genres">
						{#each data.genres as g (g)}<li>{g}</li>{/each}
					</ul>
				{/if}
				{#if data.tagline}<p class="tagline">{data.tagline}</p>{/if}
				{#if data.overview}<p class="overview">{data.overview}</p>{/if}
				{#if facts.length}
					<dl class="facts">
						{#each facts as [term, value] (term)}
							<div><dt>{term}</dt><dd>{value}</dd></div>
						{/each}
					</dl>
				{/if}
				<div class="links">
					<ExternalId site="TMDB" href={tmdbPage(mediaType, tmdbId)} id={String(tmdbId)} />
					{#if data.imdb_id}
						<ExternalId site="IMDb" href={imdbPage(data.imdb_id)} id={data.imdb_id} />
					{/if}
					{#if isManager && data.in_catalog}
						<button type="button" class="small secondary" onclick={() => openBlock()}>Block claims…</button>
					{/if}
				</div>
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
			<div class="work-head">
				<h2 id="work-heading">Claims</h2>
				{#if claimable && data.in_catalog && variants.length && !wholeBlock}
					<!-- The dialog picks the season, including one TMDB doesn't list. -->
					<button type="button" class="claim-button" onclick={() => openClaim()}>Claim</button>
				{/if}
			</div>
			{#if !taken.length && !released.length}
				<p class="muted">Nothing claimed or released yet.</p>
			{:else}
				<div class="taken">
					{#if taken.length}
						<h3>Claimed</h3>
						<ul>
							{#each taken as c (c.id)}
								<li>
									{#if mediaType === 'tv'}{scope(c.season_number)}{#if c.season_number !== null && unlisted.has(c.season_number)}
											<NotOnTmdb />{/if} · {/if}{c.variant_label}
									<PublicLabel label={c.public_label} />
									<span class="muted">· <MemberName name={c.member} /></span>
									{@render claimActions(c)}
								</li>
							{/each}
						</ul>
					{/if}
					{#if released.length}
						<h3>Already released</h3>
						<ul>
							{#each released as r (`${r.season_number}|${r.label}`)}
								<li>{#if mediaType === 'tv'}{scope(r.season_number)} · {/if}{r.label}</li>
							{/each}
						</ul>
					{/if}
				</div>
			{/if}
			{#if mediaType === 'tv' && data.episode_groups.length}
				<details class="season-orders">
					<summary>Other season orders on TMDB ({data.episode_groups.length})</summary>
					<p class="subtle">
						TMDB's episode groups split this series in other ways. Releases often follow one of them.
						{#if claimable && data.in_catalog && !wholeBlock}Pick a part to claim it under that season number.{/if}
					</p>
					{#each data.episode_groups as g (g.id)}
						<h3>{g.name ?? 'Unnamed group'}{#if g.type && GROUP_TYPES[g.type]}<span class="muted"> · {GROUP_TYPES[g.type]}</span>{/if}</h3>
						<ul>
							{#each g.parts as p, i (i)}
								<li>
									<span>{p.name ?? `Part ${p.part_order ?? i + 1}`}</span>
									<span class="muted">· {episodeRange(p)}{#if p.episode_count} · {p.episode_count} ep{/if}{#if p.air_date} · {p.air_date.slice(0, 4)}{/if}</span>
									{#if claimable && data.in_catalog && variants.length && !wholeBlock && p.part_order !== null && Number.isInteger(p.part_order)}
										<button type="button" class="small secondary" onclick={() => usePart(g, p)}
											aria-label={`Claim ${g.name ?? 'group'}, ${p.name ?? 'part'} as season ${p.part_order}`}
											>Claim as Season {p.part_order}…</button>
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
									<PublicLabel label={c.public_label} />
									<span class="muted">· <MemberName name={c.member} /> · {c.state} · claimed {date(c.created_at)}</span>
								</summary>
								{#if c.notes}<p class="notes"><strong>Your notes:</strong> {c.notes}</p>{/if}
								{@render claimActions(c)}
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
						<li class="release-row">
							<SeenBadges {sources} seen={r.seen_on} />
							<span>{scope(r.season_number)} · {r.variant_label} · {#if r.name}<code>{r.name}</code>{:else}{r.title}{/if}
								<span class="muted">· seen {date(r.first_seen_at)}</span></span></li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}
	<ClaimDialog bind:this={claimDialog} onclaimed={reload} />
	<ClaimDeleteDialog bind:this={deleteDialog} ondeleted={reload} />
	<BlockDialog bind:this={blockDialog} onsaved={blockSaved} />
</main>

{#snippet claimActions(c: ClaimInfo)}
	{#if canEdit(c) || canDelete(c)}
		<span class="claim-actions">
			{#if canEdit(c)}
				<button type="button" class="small secondary" onclick={() => claimDialog.edit(c)}
					aria-label={`Edit the ${c.variant_label} claim, ${scope(c.season_number)}`}>Edit</button>
			{/if}
			{#if canDelete(c)}
				<button type="button" class="small secondary" onclick={() => deleteDialog.open(c)}
					aria-label={`Delete the ${c.variant_label} claim, ${scope(c.season_number)}`}>Delete</button>
			{/if}
		</span>
	{/if}
{/snippet}

<style>
	@layer components {
		.release-row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.3rem var(--space-2);
			align-items: center;
		}
		.title-head {
			display: grid;
			grid-template-columns: clamp(7rem, 22vw, 12rem) 1fr;
			gap: var(--space-5);
			align-items: start;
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
		.title-line {
			display: flex;
			align-items: center;
			gap: var(--space-2);
			margin-block-end: var(--space-1);
		}
		.title-line h1 {
			margin: 0;
		}
		.year {
			font-weight: 400;
			color: var(--muted);
		}
		.facts {
			display: grid;
			grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr));
			gap: var(--space-2) var(--space-4);
			margin: var(--space-3) 0;
			padding-block: var(--space-3);
			border-block: 1px solid var(--border);
			font-size: var(--text-sm);
		}
		.facts dt {
			color: var(--subtle);
			font-size: var(--text-xs);
			font-weight: 600;
			letter-spacing: 0.04em;
			text-transform: uppercase;
		}
		.facts dd {
			margin: 0;
		}
		.links {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-2) var(--space-4);
			font-size: var(--text-sm);
		}
		main {
			display: grid;
			gap: 1rem;
		}
		h1 {
			margin-block-end: 0;
		}
		h2 {
			font-size: var(--text-lg);
		}
		.meta,
		.genres,
		.tagline,
		.overview {
			margin: 0 0 var(--space-2);
		}
		.genres {
			list-style: none;
			padding: 0;
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-1);
			font-size: var(--text-sm);
		}
		.genres li {
			padding: 0.05rem 0.55rem;
			border: 1px solid var(--border);
			border-radius: 999px;
		}
		.tagline {
			font-style: italic;
			color: var(--muted);
		}
		.overview {
			max-width: 65ch;
			line-height: 1.5;
		}
		.work-head {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-3);
			align-items: center;
			margin-block-end: var(--space-2);
		}
		.work-head h2 {
			margin: 0;
		}
		.taken {
			display: grid;
			gap: var(--space-2);
		}
		.taken h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		.taken ul {
			list-style: none;
			margin: 0;
			padding: 0;
		}
		.claim-button {
			margin-inline-start: auto;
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
		.claim-actions {
			display: inline-flex;
			gap: var(--space-2);
			margin-inline-start: var(--space-2);
		}
		.claim-actions button.small {
			padding: 0.1rem 0.5rem;
			font-size: var(--text-sm);
		}
		.notes {
			margin: 0.5rem 0 0;
			white-space: pre-line;
		}
		.events {
			margin: 0.5rem 0 0;
			padding-left: 1.25rem;
			font-size: var(--text-sm);
		}
	}
</style>
