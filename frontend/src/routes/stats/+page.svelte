<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// Group stats (docs/scope/stats.md): releases and completions per month and
	// per member. The range lives in the URL (?range=2025, ?range=all).
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type Stats, type StatsMember, type StatsMonth } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import MemberName from '#lib/MemberName.svelte';
	import Select from '#lib/components/Select.svelte';
	import { untrack } from 'svelte';

	const range = $derived(page.url.searchParams.get('range') ?? '');

	let result = $state<Stats | null>(null);
	let error = $state<string | null>(null);
	// Years seen so far, so the picker keeps them while a new range loads.
	let years = $state<number[]>([]);

	function thisMonth(): string {
		const now = new Date();
		return `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, '0')}`;
	}

	/** The API's from/to for a range value; empty means its default (last 12 months). */
	function query(value: string, known: number[]): URLSearchParams {
		const q = new URLSearchParams();
		const now = thisMonth();
		if (value === 'all') {
			if (known.length) {
				q.set('from', `${Math.min(...known)}-01`);
				q.set('to', now);
			}
		} else if (/^\d{4}$/.test(value)) {
			q.set('from', `${value}-01`);
			q.set('to', value === now.slice(0, 4) ? now : `${value}-12`);
		}
		return q;
	}

	$effect(() => {
		const value = range;
		let cancelled = false;
		const load = (known: number[]) => api.stats(query(value, known));
		// "All time" needs the first year; the default range's answer carries it.
		const known = untrack(() => years);
		const pending =
			value === 'all' && !known.length
				? api.stats(new URLSearchParams()).then((r) => load(r.years))
				: load(known);
		pending
			.then((r) => {
				if (cancelled) return;
				result = r;
				years = r.years;
				error = null;
			})
			.catch((e) => {
				if (!cancelled) error = e.message;
			});
		return () => {
			cancelled = true;
		};
	});

	const options = $derived([
		{ value: '', label: 'Last 12 months' },
		...years.map((y) => ({ value: String(y), label: String(y) })),
		{ value: 'all', label: 'All time' }
	]);

	function pick(value: string) {
		goto(value ? `?range=${value}` : page.url.pathname);
	}

	const nf = new Intl.NumberFormat();
	const n = (v: number) => nf.format(v);
	const plural = (v: number, word: string) => `${nf.format(v)} ${word}${v === 1 ? '' : 's'}`;

	function monthName(month: string, style: 'short' | 'long' = 'short'): string {
		const [y, m] = month.split('-').map(Number);
		return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, {
			month: style,
			year: style === 'long' ? 'numeric' : undefined,
			timeZone: 'UTC'
		});
	}

	// ---------------------------------------------------------------- chart

	const completions = (m: StatsMonth) => m.movies + m.seasons;

	let chartWidth = $state(640);
	const HEIGHT = 220;
	const PAD = { top: 12, right: 8, bottom: 28, left: 40 };
	const BAR_MAX = 24;
	const GAP = 2;

	/** A rounded tick step: 1, 2, 5 × 10^k, about four ticks up to max. */
	function ticks(max: number): number[] {
		if (max <= 0) return [0];
		const raw = max / 4;
		const power = 10 ** Math.floor(Math.log10(raw));
		const step = Math.max(1, [1, 2, 5, 10].map((f) => f * power).find((s) => s >= raw) ?? raw);
		const out = [];
		for (let v = 0; v <= max + step * 0.001; v += step) out.push(Math.round(v));
		if (out[out.length - 1] < max) out.push(out[out.length - 1] + Math.round(step));
		return out.length > 1 ? out : [0, Math.max(1, Math.round(step))];
	}

	const chart = $derived.by(() => {
		const months = result?.months ?? [];
		const max = Math.max(0, ...months.map((m) => Math.max(m.releases, completions(m))));
		const yTicks = ticks(Math.max(max, 1));
		const top = yTicks[yTicks.length - 1];
		const plotW = Math.max(1, chartWidth - PAD.left - PAD.right);
		const plotH = HEIGHT - PAD.top - PAD.bottom;
		const band = months.length ? plotW / months.length : plotW;
		const bar = Math.max(2, Math.min(BAR_MAX, (band * 0.7 - GAP) / 2));
		const y = (v: number) => PAD.top + plotH - (v / top) * plotH;
		// Label every month when they fit, else every nth (always January).
		const every = Math.max(1, Math.ceil(40 / band));
		return { months, yTicks, plotW, plotH, band, bar, y, every };
	});

	/** A column from the baseline with a 4px rounded top; flat when tiny. */
	function column(x: number, value: number): string {
		const top = chart.y(value);
		const base = chart.y(0);
		const h = base - top;
		if (h <= 0) return '';
		const r = Math.min(4, h, chart.bar / 2);
		const w = chart.bar;
		return `M${x},${base}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${base}Z`;
	}

	let hover = $state<number | null>(null);

	// ---------------------------------------------------------------- members

	type SortKey = 'member' | 'completions' | 'movies' | 'seasons' | 'episodes' | 'last' | 'points' | 'points_all_time';
	let sortKey = $state<SortKey>('completions');
	let sortDesc = $state(true);

	function sortBy(key: SortKey) {
		if (sortKey === key) sortDesc = !sortDesc;
		else {
			sortKey = key;
			sortDesc = key !== 'member';
		}
	}

	function sortValue(m: StatsMember, key: SortKey): number | string {
		switch (key) {
			case 'member':
				return m.username.toLowerCase();
			case 'completions':
				return m.movies + m.seasons;
			case 'last':
				return m.last_completed_at ? Date.parse(m.last_completed_at) : 0;
			default:
				return m[key] ?? 0;
		}
	}

	const members = $derived.by(() => {
		const list = [...(result?.members ?? [])];
		// The server's order (completions, then episodes, then name) breaks ties.
		const order = new Map(list.map((m, i) => [m.id, i]));
		list.sort((a, b) => {
			const va = sortValue(a, sortKey);
			const vb = sortValue(b, sortKey);
			const cmp = va < vb ? -1 : va > vb ? 1 : 0;
			return (sortDesc ? -cmp : cmp) || order.get(a.id)! - order.get(b.id)!;
		});
		return list;
	});

	function ariaSort(key: SortKey): 'ascending' | 'descending' | undefined {
		return sortKey === key ? (sortDesc ? 'descending' : 'ascending') : undefined;
	}

	const points = (v: number | null) => (v === null ? '—' : nf.format(v));
</script>

{#snippet sortHeader(key: SortKey, label: string, numeric = true)}
	<th scope="col" aria-sort={ariaSort(key)} class:num={numeric}>
		<button type="button" class="sort" onclick={() => sortBy(key)}
			>{label}{#if sortKey === key}<span aria-hidden="true">{sortDesc ? ' ↓' : ' ↑'}</span>{/if}</button
		>
	</th>
{/snippet}

<main>
	<div class="heading">
		<h1>Stats</h1>
		<div class="field range">
			<label for="range">Range</label>
			<Select id="range" value={range} onchange={pick} {options} />
		</div>
	</div>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if result}
		{@const t = result.totals}
		<p class="muted intro">
			{monthName(result.start, 'long')} to {monthName(result.end, 'long')}. Months are counted in UTC.
		</p>

		<section aria-labelledby="totals-heading">
			<h2 id="totals-heading" class="visually-hidden">Totals</h2>
			<dl class="tiles">
				<div class="tile"><dt>Releases</dt><dd>{n(t.releases)}</dd></div>
				<div class="tile">
					<dt>Completions</dt>
					<dd>{n(t.movies + t.seasons)}</dd>
					<p class="muted small">{plural(t.movies, 'movie')}, {plural(t.seasons, 'season')}</p>
				</div>
				<div class="tile"><dt>Episodes</dt><dd>{n(t.episodes)}</dd></div>
				<div class="tile">
					<dt>Members who completed</dt>
					<dd>{n(t.members_completed)}</dd>
					<p class="muted small">of {n(t.active_members)} active now</p>
				</div>
				<div class="tile"><dt>Active claims now</dt><dd>{n(t.active_claims)}</dd></div>
			</dl>
		</section>

		<section class="card chart-card" aria-labelledby="months-heading">
			<h2 id="months-heading">Per month</h2>
			<ul class="legend" aria-label="Legend">
				<li><span class="swatch releases" aria-hidden="true"></span>Releases</li>
				<li><span class="swatch completions" aria-hidden="true"></span>Completions (movies and seasons)</li>
			</ul>
			<div class="chart" bind:clientWidth={chartWidth}>
				<svg width={chartWidth} height={HEIGHT} role="img"
					aria-label="Releases and completions per month; the table below has the numbers.">
					{#each chart.yTicks as v (v)}
						<line class="grid" x1={PAD.left} x2={PAD.left + chart.plotW} y1={chart.y(v)} y2={chart.y(v)} />
						<text class="axis" x={PAD.left - 6} y={chart.y(v)} dy="0.32em" text-anchor="end">{n(v)}</text>
					{/each}
					{#each chart.months as m, i (m.month)}
						{@const x0 = PAD.left + i * chart.band}
						{@const left = x0 + (chart.band - (chart.bar * 2 + GAP)) / 2}
						{#if hover === i}<rect class="band" x={x0} y={PAD.top} width={chart.band} height={chart.plotH} />{/if}
						<path class="bar releases" d={column(left, m.releases)} />
						<path class="bar completions" d={column(left + chart.bar + GAP, completions(m))} />
						{#if i % chart.every === 0 || m.month.endsWith('-01')}
							<text class="axis" x={x0 + chart.band / 2} y={HEIGHT - PAD.bottom + 16} text-anchor="middle"
								>{m.month.endsWith('-01') || i === 0 ? `${monthName(m.month)} ’${m.month.slice(2, 4)}` : monthName(m.month)}</text
							>
						{/if}
						<!-- A mouse or pen hovers. A finger taps: pointerleave fires the moment it lifts, which
						     would hide the tooltip at once, so touch toggles on pointerup instead (a scroll ends
						     in pointercancel, so scrolling past the chart doesn't open one). -->
						<!-- svelte-ignore a11y_no_static_element_interactions -->
						<rect class="hit" x={x0} y={PAD.top} width={chart.band} height={chart.plotH + PAD.bottom}
							onpointerenter={(e) => { if (e.pointerType !== 'touch') hover = i; }}
							onpointerleave={(e) => { if (e.pointerType !== 'touch') hover = null; }}
							onpointerup={(e) => { if (e.pointerType === 'touch') hover = hover === i ? null : i; }} />
					{/each}
					<line class="baseline" x1={PAD.left} x2={PAD.left + chart.plotW} y1={chart.y(0)} y2={chart.y(0)} />
				</svg>
				{#if hover !== null && chart.months[hover]}
					{@const m = chart.months[hover]}
					{@const cx = PAD.left + (hover + 0.5) * chart.band}
					<div class="tooltip" role="status" style:left="{cx}px" class:flip={cx > chartWidth * 0.7}>
						<strong>{monthName(m.month, 'long')}</strong>
						<span><span class="swatch releases" aria-hidden="true"></span>Releases {n(m.releases)}</span>
						<span><span class="swatch completions" aria-hidden="true"></span>Completions {n(completions(m))}</span>
						<span class="muted">{plural(m.movies, 'movie')}, {plural(m.seasons, 'season')}, {plural(m.episodes, 'episode')}</span>
					</div>
				{/if}
			</div>
			<details>
				<summary>Table</summary>
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="months-heading">
					<table>
						<thead>
							<tr>
								<th scope="col">Month</th>
								<th scope="col" class="num">Releases</th>
								<th scope="col" class="num">Completions</th>
								<th scope="col" class="num">Movies</th>
								<th scope="col" class="num">Seasons</th>
								<th scope="col" class="num">Episodes</th>
							</tr>
						</thead>
						<tbody>
							{#each result.months as m (m.month)}
								<tr>
									<th scope="row">{monthName(m.month, 'long')}</th>
									<td class="num">{n(m.releases)}</td>
									<td class="num">{n(completions(m))}</td>
									<td class="num">{n(m.movies)}</td>
									<td class="num">{n(m.seasons)}</td>
									<td class="num">{n(m.episodes)}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</details>
		</section>

		<section aria-labelledby="members-heading">
			<h2 id="members-heading">Per member</h2>
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="members-heading">
				<table>
					<thead>
						<tr>
							{@render sortHeader('member', 'Member', false)}
							{@render sortHeader('completions', 'Completions')}
							{@render sortHeader('movies', 'Movies')}
							{@render sortHeader('seasons', 'Seasons')}
							{@render sortHeader('episodes', 'Episodes')}
							{@render sortHeader('last', 'Last completion', false)}
							{#if result.points}
								{@render sortHeader('points', 'Points in range')}
								{@render sortHeader('points_all_time', 'Points all time')}
							{/if}
						</tr>
					</thead>
					<tbody>
						{#each members as m (m.id)}
							<tr class:inactive={!m.active}>
								<th scope="row"><MemberName name={m.username} />{#if !m.active}{' '}<span class="muted small">(inactive)</span>{/if}</th>
								<td class="num">{n(m.movies + m.seasons)}</td>
								<td class="num">{n(m.movies)}</td>
								<td class="num">{n(m.seasons)}</td>
								<td class="num">{n(m.episodes)}</td>
								<td>{#if m.last_completed_at}<Hint text={dateTime(m.last_completed_at)}><time datetime={m.last_completed_at}>{ago(m.last_completed_at)}</time></Hint>{:else}<span class="muted">never</span>{/if}</td>
								{#if result.points}
									<td class="num">{points(m.points)}</td>
									<td class="num">{points(m.points_all_time)}</td>
								{/if}
							</tr>
						{:else}
							<tr><td colspan="8" class="muted">No members.</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		</section>
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</main>

<style>
	@layer components {
		main {
			display: grid;
			gap: 1.25rem;
			/* Categorical slots 1 and 2 of the validated chart palette, light and dark steps. */
			--series-releases: light-dark(#257de0, #338ced);
			--series-completions: light-dark(#f47230, #e76624);
		}
		.heading {
			display: flex;
			flex-wrap: wrap;
			gap: 1rem;
			align-items: center;
			justify-content: space-between;
		}
		h1 {
			margin-block: 0;
		}
		h2 {
			margin-block: 0 0.5rem;
			font-size: var(--text-lg, 1.1rem);
		}
		.range {
			min-inline-size: 12rem;
		}
		.intro {
			margin: 0;
		}
		.small {
			font-size: var(--text-sm);
		}
		.tiles {
			display: grid;
			grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
			gap: 0.75rem;
			margin: 0;
		}
		.tile {
			padding: 0.8rem 1rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
			background: var(--surface);
		}
		.tile dt {
			font-size: var(--text-sm);
			color: var(--muted);
		}
		.tile dd {
			margin: 0.15rem 0 0;
			font-size: 1.75rem;
			font-weight: 600;
			font-variant-numeric: tabular-nums;
		}
		.tile p {
			margin: 0;
		}
		.chart-card {
			padding: 1rem;
			display: grid;
			gap: 0.5rem;
		}
		.chart-card h2 {
			margin: 0;
		}
		.legend {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem 1.25rem;
			list-style: none;
			margin: 0;
			padding: 0;
			font-size: var(--text-sm);
			color: var(--muted);
		}
		.legend li {
			display: flex;
			align-items: center;
			gap: 0.4rem;
		}
		.swatch {
			display: inline-block;
			inline-size: 0.75rem;
			block-size: 0.75rem;
			border-radius: 3px;
			margin-inline-end: 0.35rem;
			vertical-align: -0.05em;
		}
		.legend .swatch {
			margin-inline-end: 0;
		}
		.swatch.releases,
		.bar.releases {
			background: var(--series-releases);
			fill: var(--series-releases);
		}
		.swatch.completions,
		.bar.completions {
			background: var(--series-completions);
			fill: var(--series-completions);
		}
		.chart {
			position: relative;
			inline-size: 100%;
		}
		.chart svg {
			display: block;
			overflow: visible;
		}
		.grid {
			stroke: var(--border);
			stroke-width: 1;
		}
		.baseline {
			stroke: var(--subtle);
			stroke-width: 1;
		}
		.axis {
			fill: var(--subtle);
			/* px on purpose: the chart's padding and label spacing are px too. */
			font-size: 12px;
			font-variant-numeric: tabular-nums;
		}
		.band {
			fill: var(--row);
		}
		.hit {
			fill: transparent;
		}
		.tooltip {
			position: absolute;
			top: 0;
			transform: translateX(12px);
			display: grid;
			gap: 0.15rem;
			padding: 0.5rem 0.7rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
			background: var(--raised);
			color: var(--text);
			font-size: var(--text-sm);
			white-space: nowrap;
			pointer-events: none;
			box-shadow: 0 4px 16px rgb(0 0 0 / 0.15);
			z-index: 2;
		}
		.tooltip.flip {
			transform: translateX(calc(-100% - 12px));
		}
		details summary {
			cursor: pointer;
			font-size: var(--text-sm);
			color: var(--muted);
		}
		details .table-wrapper {
			margin-block-start: 0.5rem;
		}
		.num {
			text-align: end;
			font-variant-numeric: tabular-nums;
		}
		.table-wrapper :global(th.num),
		.table-wrapper :global(td.num) {
			text-align: end;
		}
		tbody th {
			font-weight: normal;
		}
		.sort {
			all: unset;
			cursor: pointer;
			font: inherit;
			text-transform: inherit;
			letter-spacing: inherit;
			color: inherit;
		}
		.sort:focus-visible {
			outline: 2px solid var(--accent);
			outline-offset: 2px;
			border-radius: 2px;
		}
		tr.inactive {
			color: var(--muted);
		}
	}
</style>
