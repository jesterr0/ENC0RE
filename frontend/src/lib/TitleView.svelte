<script lang="ts">
	// One title: its details, a season picker with the claim table (ClaimTable),
	// what is claimed and released there, then the full claim history with each
	// claim's events. Owners edit and delete their claims here; managers anyone's.
	import {
		api,
		type EpisodeGroup,
		type Group,
		type GroupPart,
		type Qualifier,
		type ClaimInfo,
		type TitleHistory,
		type Variant
	} from './api.ts';
	import BlockDialog from './BlockDialog.svelte';
	import BlockedBadge from './BlockedBadge.svelte';
	import ClaimDeleteDialog from './ClaimDeleteDialog.svelte';
	import ClaimDialog from './ClaimDialog.svelte';
	import ClaimTable from './ClaimTable.svelte';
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
	let profile = $state<Group['profile'] | null>(null);
	let qualifiers = $state<Qualifier[]>([]);
	let error = $state<string | null>(null);
	// The group may claim only movies or only seasons; hide Claim where disabled.
	let claimable = $state(true);
	let claimDialog: ClaimDialog;
	let deleteDialog: ClaimDeleteDialog;
	let blockDialog: BlockDialog;
	const isManager = $derived(session.info?.user?.role === 'manager');
	const me = $derived(session.info?.user?.username);
	// Owners change their own active claims; managers anyone's (the API decides too).
	const canEdit = (c: ClaimInfo) => c.state === 'active' && (c.member === me || isManager);
	const canDelete = (c: ClaimInfo) => isManager || (c.member === me && c.state !== 'completed');

	async function reload() {
		try {
			const [history, vs, group, qs] = await Promise.all([
				api.titleHistory(mediaType, tmdbId),
				api.variants(),
				api.group(),
				api.qualifiers()
			]);
			[data, variants, qualifiers] = [history, vs, qs];
			profile = group.profile;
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
	// Specials come last in the picker, so they never need a toggle.
	const visibleRows = $derived(specials ? [...rows, 0] : rows);

	// One season at a time: the picked one, else the first still open to claim,
	// else the first.
	let pickedSeason = $state<number | null>(null);
	const openCount = (season: number | null) =>
		variants.filter((v) => cell(season, v.key).state !== 'claimed').length;
	const season = $derived<number | null>(
		mediaType === 'movie'
			? null
			: (visibleRows.find((n) => n === pickedSeason) ??
					visibleRows.find((n) => openCount(n) > 0 && !blockOf(n)) ??
					visibleRows[0] ??
					null)
	);
	const taken = $derived(
		data?.claims.filter((c) => c.state === 'active' && c.season_number === season) ?? []
	);
	const released = $derived([
		...new Map(
			(data?.releases ?? [])
				.filter((r) => r.season_number === season)
				.map((r) => [r.variant_key, r.variant_label])
		).values()
	]);
	function seasonOption(n: number | null) {
		const parts = [scope(n)];
		if (blockOf(n)) parts.push('blocked');
		else if (variants.length && openCount(n) === 0) parts.push('all claimed');
		else if (openCount(n) < variants.length) parts.push(`${variants.length - openCount(n)} claimed`);
		return { value: String(n), label: parts.join(' · ') };
	}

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
	// Set when a part of a TMDB episode group filled in the number; cleared on edit.
	let otherFrom = $state<string | null>(null);
	let seasonInput = $state<HTMLInputElement>();
	function claimOther(event: SubmitEvent) {
		event.preventDefault();
		if (otherSeason === null) return;
		claimDialog.open(
			{ media_type: 'tv', tmdb_id: tmdbId, season_number: otherSeason, variant_key: '' },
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

	/** 135 → "2h 15m". */
	const duration = (minutes: number) =>
		minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ''}`;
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
				<p class="muted meta">
					{[
						mediaType === 'movie' ? 'Movie' : 'Series',
						data.release_date?.slice(0, 4),
						data.runtime ? duration(data.runtime) : null,
						mediaType === 'tv' && listedCount
							? `${listedCount} season${listedCount === 1 ? '' : 's'}`
							: null,
						data.episode_count ? `${data.episode_count} episodes` : null,
						data.status,
						data.in_catalog ? null : 'not in the catalog any more'
					]
						.filter(Boolean)
						.join(' · ')}
					{#if data.vote_average && data.vote_count}
						<span class="rating" title={`${data.vote_count.toLocaleString()} votes on TMDB`}
							>· <span aria-hidden="true">★</span> {data.vote_average.toFixed(1)}<span class="visually-hidden">
								out of 10 on TMDB</span
							></span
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
			<div class="work-head">
				<h2 id="work-heading">Claim</h2>
				{#if mediaType === 'tv' && visibleRows.length}
					<Select
						class="season-pick"
						aria-label="Season"
						value={String(season)}
						options={visibleRows.map(seasonOption)}
						onchange={(v) => (pickedSeason = Number(v))}
					/>
					{#if season !== null && unlisted.has(season)}<NotOnTmdb />{/if}
					{#if season !== null && blockOf(season) && !wholeBlock}<BlockedBadge reason={blockOf(season)?.reason ?? ''} />{/if}
				{/if}
			</div>
			{#if mediaType === 'tv' && !visibleRows.length}
				<p class="muted">No seasons in the catalog.</p>
			{:else}
				{@const blocked = blockOf(season)}
				{#if claimable && !blocked && profile}
					<!-- A new season starts a fresh set of rows. -->
					{#key season}
						<ClaimTable
							{profile}
							work={{ media_type: mediaType, tmdb_id: tmdbId, season_number: season }}
							scope={scope(season)}
							taken={(key) => cell(season, key).state === 'claimed'}
							onsaved={reload}
						/>
					{/key}
				{/if}
				{#if taken.length || released.length}
					<div class="taken">
						{#if taken.length}
							<h3>Claimed</h3>
							<ul>
								{#each taken as c (c.id)}
									<li>
										{c.variant_label} <span class="muted">· <MemberName name={c.member} /></span>
										{@render claimActions(c)}
									</li>
								{/each}
							</ul>
						{/if}
						{#if released.length}
							<h3>Already released</h3>
							<ul>
								{#each released as label (label)}<li>{label}</li>{/each}
							</ul>
						{/if}
					</div>
				{/if}
			{/if}
			{#if mediaType === 'tv' && claimable && data.in_catalog && variants.length && !wholeBlock}
				<form class="other-season" onsubmit={claimOther} aria-labelledby="other-heading">
					<h3 id="other-heading">Claim another season</h3>
					<div class="field">
						<label for="other-season">Season</label>
						<input id="other-season" type="number" inputmode="numeric" min="0" max="9999" required
							bind:value={otherSeason} bind:this={seasonInput} oninput={() => (otherFrom = null)}
							aria-describedby="other-hint" />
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
						<li>{scope(r.season_number)} · {r.variant_label} · {#if r.name}<code>{r.name}</code>{:else}{r.title}{/if}
							<span class="muted">· seen {date(r.first_seen_at)}</span></li>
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
	.work-head :global(.season-pick) {
		max-width: min(100%, 22rem);
	}
	.taken {
		margin-block-start: var(--space-4);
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
</style>
