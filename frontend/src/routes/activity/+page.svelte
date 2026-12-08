<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Managers' activity log (docs/scope/activity-log.md): who changed what, and
	// when. Filters live in the URL so a view can be shared or bookmarked.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type ActivityEntry, type ActivityPage } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import MemberName from '#lib/MemberName.svelte';
	import Pager from '#lib/Pager.svelte';
	import Select from '#lib/components/Select.svelte';
	import { session } from '#lib/session.svelte.ts';

	const FILTERS = ['area', 'actor', 'target', 'from', 'to'] as const;

	const params = $derived(page.url.searchParams);
	const pageNumber = $derived(Math.max(1, Number(params.get('page')) || 1));

	let result = $state<ActivityPage | null>(null);
	let error = $state<string | null>(null);
	const totalPages = $derived(result ? Math.max(1, Math.ceil(result.total / result.page_size)) : 1);

	$effect(() => {
		if (!isStaff(session.info?.user?.role)) return;
		const q = new URLSearchParams({ page: String(pageNumber) });
		for (const key of FILTERS) {
			const value = params.get(key);
			if (value) q.set(key, value);
		}
		let cancelled = false;
		api
			.activity(q)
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
		// The target filter comes from a link; keep it until cleared.
		const target = params.get('target');
		if (target) next.set('target', target);
		goto(`?${next}`);
	}

	function withParams(changes: Record<string, string | null>): string {
		const next = new URLSearchParams(params.toString());
		next.delete('page');
		for (const [key, value] of Object.entries(changes)) {
			if (value === null) next.delete(key);
			else next.set(key, value);
		}
		const text = next.toString();
		return text ? `?${text}` : page.url.pathname;
	}

	function pageHref(n: number): string {
		const next = new URLSearchParams(params.toString());
		next.set('page', String(n));
		return `?${next}`;
	}

	/** The sentence split around its target, so the target can be a link. */
	function parts(e: ActivityEntry): [string, string] {
		const at = e.sentence.indexOf('{target}');
		return at < 0 ? [e.sentence, ''] : [e.sentence.slice(0, at), e.sentence.slice(at + '{target}'.length)];
	}

	/** Where the target lives in the site, when it has a page. */
	function openHref(e: ActivityEntry): string | null {
		if (e.target_id === null) return null;
		switch (e.target_type) {
			case 'movie':
			case 'tv':
				return `/title/${e.target_type}/${e.target_id}`;
			case 'tool':
				return `/tools#tool-${e.target_id}`;
			case 'forum_topic': {
				const post = typeof e.details.post === 'number' ? `?post=${e.details.post}` : '';
				return `/forum/topic/${e.target_id}${post}`;
			}
			default:
				return null;
		}
	}

	/** "claims.active_limit" → "active limit". */
	function fieldName(key: string): string {
		return key.slice(key.lastIndexOf('.') + 1).replaceAll('_', ' ');
	}

	function show(value: unknown): string {
		if (value === null || value === undefined) return 'none';
		if (value === true) return 'on';
		if (value === false) return 'off';
		if (Array.isArray(value)) return value.length ? value.map(show).join(', ') : 'none';
		if (typeof value === 'object') return JSON.stringify(value);
		return String(value);
	}

	/** Details other than `changes` and the forum post id. */
	function extras(e: ActivityEntry): [string, unknown][] {
		return Object.entries(e.details).filter(([k]) => k !== 'changes' && k !== 'post');
	}

	const targetFilter = $derived(params.get('target'));
	const targetName = $derived(result?.target_label || targetFilter);
</script>

<main>
	<h1>Activity</h1>
	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		<p class="muted intro">What managers and forum moderators changed, newest first. Members' own claims and posts aren't listed here.</p>

		<form class="filters card" onsubmit={applyFilters} role="search" aria-label="Filter activity">
			<div class="field">
				<label for="area">Area</label>
				<Select id="area" name="area" value={params.get('area') ?? ''} options={[
					{ value: '', label: 'Any' },
					...(result?.areas ?? []).map((a) => ({ value: a.key, label: a.name }))
				]} />
			</div>
			<div class="field">
				<label for="actor">By</label>
				<Select id="actor" name="actor" value={params.get('actor') ?? ''} options={[
					{ value: '', label: 'Anyone' },
					...(result?.actors ?? []).map((a) => ({ value: String(a.id), label: a.username }))
				]} />
			</div>
			<div class="field">
				<label for="from">From</label>
				<input id="from" name="from" type="date" value={params.get('from') ?? ''} />
			</div>
			<div class="field">
				<label for="to">To</label>
				<input id="to" name="to" type="date" value={params.get('to') ?? ''} />
			</div>
			<button type="submit">Apply</button>
		</form>

		{#if targetFilter}
			<p class="target-filter">
				Only entries about <strong>{targetName}</strong>
				<a href={withParams({ target: null })}>Show all</a>
			</p>
		{/if}

		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if result}
			<p class="muted">{result.total.toLocaleString()} entr{result.total === 1 ? 'y' : 'ies'}</p>
			<ol class="list">
				{#each result.items as e (e.id)}
					{@const [before, after] = parts(e)}
					{@const open = openHref(e)}
					{@const changes = Object.entries(e.details.changes ?? {})}
					{@const more = extras(e)}
					<li class="entry" data-action={e.action}>
						<div class="line">
							<span class="who">{#if e.actor_id !== null}<MemberName name={e.actor_name} />{:else}{e.actor_name}{' '}<span class="muted">(former member)</span>{/if}</span>
							<span class="what">{before}{#if e.target_label}{#if e.target_id !== null}<Hint text="Only entries about this">{#snippet trigger(props)}<a
										{...props}
										href={withParams({ target: `${e.target_type}:${e.target_id}` })}
										>{e.target_label}</a
									>{/snippet}</Hint>{:else}<strong>{e.target_label}</strong>{/if}{/if}{after}</span>
							{#if open}<a class="open small" href={open}>Open</a>{/if}
							<Hint text={dateTime(e.at)}><time class="muted small" datetime={e.at}>{ago(e.at)}</time></Hint>
						</div>
						{#if changes.length || more.length}
							<dl class="details small">
								{#each changes as [field, pair] (field)}
									<dt>{fieldName(field)}</dt>
									<dd>{#if pair === null}<span class="muted">changed (text not kept)</span>{:else}<span class="before">{show(pair[0])}</span> → <span class="after">{show(pair[1])}</span>{/if}</dd>
								{/each}
								{#each more as [key, value] (key)}
									<dt>{fieldName(key)}</dt>
									<dd>{show(value)}</dd>
								{/each}
							</dl>
						{/if}
					</li>
				{:else}
					<li class="muted">Nothing matches.</li>
				{/each}
			</ol>
			<Pager page={pageNumber} pages={totalPages} href={pageHref} label="Activity pages" />
		{/if}
	{/if}
</main>

<style>
	@layer components {
		main {
			display: grid;
			gap: 1rem;
		}
		h1 {
			margin-block-end: 0;
		}
		.intro {
			margin: 0;
		}
		.filters {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
			padding: 1rem;
		}
		.target-filter {
			margin: 0;
			display: flex;
			gap: 0.75rem;
			align-items: baseline;
		}
		.list {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			border-block-start: 1px solid var(--border);
		}
		.entry {
			display: grid;
			gap: 0.35rem;
			padding-block: 0.6rem;
			border-block-end: 1px solid var(--border);
		}
		.line {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: baseline;
		}
		.what {
			flex: 1;
			min-width: 12rem;
			overflow-wrap: anywhere;
		}
		.small {
			font-size: var(--text-sm);
		}
		.details {
			display: grid;
			grid-template-columns: max-content 1fr;
			gap: 0.15rem 0.75rem;
			margin: 0;
			padding-inline-start: 1.6rem;
		}
		.details dt {
			color: var(--muted);
		}
		.details dd {
			margin: 0;
			overflow-wrap: anywhere;
		}
		.before {
			text-decoration: line-through;
			color: var(--muted);
		}
	}
</style>
