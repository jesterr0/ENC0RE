<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// Tracker requests (docs/scope/request-sources.md): what members asked for on the
	// trackers, open ones first. Each row links to the tracker, the title page and
	// shows who in the group has claimed the unit. Filters live in the URL.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type RequestPage } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import MemberName from '#lib/MemberName.svelte';
	import Pager from '#lib/Pager.svelte';
	import { askText, reward, STATE_NAME } from '#lib/requests.ts';
	import Select from '#lib/components/Select.svelte';

	const PAGE_SIZE = 50;
	const params = $derived(page.url.searchParams);
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));
	let result = $state<RequestPage | null>(null);
	let error = $state<string | null>(null);
	let loading = $state(false);

	$effect(() => {
		const query = new URLSearchParams({ page: String(pageNumber), page_size: String(PAGE_SIZE) });
		for (const key of ['state', 'source', 'media_type']) {
			const v = params.get(key);
			if (v) query.set(key, v);
		}
		loading = true;
		let cancelled = false;
		api
			.requests(query)
			.then((r) => {
				if (!cancelled) {
					result = r;
					error = null;
				}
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
		goto(`?${next}`, { reset: false });
	}

	function pageHref(n: number) {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		return `?${next}`;
	}

	const pages = $derived(result ? Math.max(1, Math.ceil(result.total / PAGE_SIZE)) : 1);
</script>

<main>
	<h1>Requests</h1>
	<p class="muted">
		What people asked for on the trackers. Open requests first, highest reward first. A request closes when
		the tracker says it is filled or when the group's release shows up here.
	</p>

	<form class="filters card" onsubmit={applyFilters}>
		<div class="field">
			<label for="state">Status</label>
			<Select id="state" name="state" value={params.get('state') ?? ''} options={[
				{ value: '', label: 'Any' },
				{ value: 'open', label: 'Open' },
				{ value: 'pending', label: 'Pending' },
				{ value: 'filled', label: 'Filled' }
			]} />
		</div>
		{#if (result?.sources.length ?? 0) > 1}
			<div class="field">
				<label for="source">Source</label>
				<Select id="source" name="source" value={params.get('source') ?? ''} options={[
					{ value: '', label: 'Any' },
					...(result?.sources ?? []).map((s) => ({ value: s.name, label: s.label }))
				]} />
			</div>
		{/if}
		<div class="field">
			<label for="media_type">Type</label>
			<Select id="media_type" name="media_type" value={params.get('media_type') ?? ''} options={[
				{ value: '', label: 'Any' },
				{ value: 'movie', label: 'Movies' },
				{ value: 'tv', label: 'TV seasons' }
			]} />
		</div>
		<button type="submit">Apply</button>
	</form>

	{#if error}<p class="error" role="alert">{error}</p>{/if}

	{#if result}
		<p class="muted" aria-live="polite">
			{result.total.toLocaleString()} {result.total === 1 ? 'request' : 'requests'}{#if loading} · updating…{/if}
		</p>
		<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div class="table-wrapper" tabindex="0" role="region" aria-label="Requests">
			<table>
				<thead>
					<tr>
						<th scope="col">Request</th>
						<th scope="col">Asks for</th>
						<th scope="col">Reward</th>
						<th scope="col">Status</th>
						<th scope="col">Asked</th>
					</tr>
				</thead>
				<tbody>
					{#each result.items as r (r.id)}
						{@const bounty = reward(r.reward_amount, r.reward_unit)}
						<tr>
							<th scope="row">
								{#if r.title && r.media_type}
									<a href={`/title/${r.media_type}/${r.tmdb_id}`}>{r.title}</a>
								{:else}
									<Hint text={r.message}>{r.name}</Hint>
								{/if}
								{#if r.url}
									<a class="tracker" href={r.url} rel="noopener noreferrer" target="_blank"
										>on {r.source_label}<span class="visually-hidden"> (opens the tracker)</span></a
									>
								{/if}
							</th>
							<td data-label="Asks for">
								{#if r.media_type}{askText(r)}{:else}<Hint text={r.message}><span class="muted"
										>no title yet</span
									></Hint>{/if}
							</td>
							<td data-label="Reward">{bounty ?? '—'}</td>
							<td data-label="Status">
								<span class="state state-{r.state}">{STATE_NAME[r.state]}</span>
								{#if r.fulfilled && r.state === 'filled'}<span class="muted"> · released</span>{/if}
								{#if r.claimed_by}<span class="muted"> · claimed by <MemberName name={r.claimed_by} /></span>{/if}
								{#if r.claimed_on_tracker}<span class="muted"> · claimed on the tracker</span>{/if}
							</td>
							<td data-label="Asked"
								><Hint text={dateTime(r.requested_at)}><time datetime={r.requested_at}>{ago(r.requested_at)}</time></Hint></td
							>
						</tr>
					{:else}
						<tr><td colspan="5" class="muted">Nothing matches these filters.</td></tr>
					{/each}
				</tbody>
			</table>
		</div>
		<Pager page={result.page} {pages} href={pageHref} label="Request pages" />
	{/if}
</main>

<style>
	@layer components {
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
			padding: 1rem;
			margin-block-end: 1rem;
		}
		tbody th {
			font-weight: 550;
		}
		.tracker {
			display: block;
			font-weight: 400;
			font-size: var(--text-sm);
		}
		.state {
			font-weight: 600;
		}
		.state-open {
			color: var(--accent);
		}
		.state-filled {
			color: var(--muted);
		}
	}
</style>
