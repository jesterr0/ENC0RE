<script lang="ts">
	// Admin-only view of the warnings and errors Encore stored (enc0re.logs). Filters live
	// in the URL so a view can be linked (the Overview does). Older entries load below.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type LogConfig, type LogEntry } from '#lib/api.ts';
	import CopyButton from '#lib/CopyButton.svelte';
	import Hint from '#lib/components/Hint.svelte';
	import Select from '#lib/components/Select.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { isAdmin } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	const FILTERS = ['level', 'component', 'q', 'since', 'until'] as const;
	const levelNames = { warning: 'Warning', error: 'Error', critical: 'Critical' };

	const params = $derived(page.url.searchParams);
	let items = $state<LogEntry[]>([]);
	let next = $state<number | null>(null);
	let components = $state<string[]>([]);
	let error = $state<string | null>(null);
	let loading = $state(true);
	let loaded = $state(false);

	function query(before?: number): URLSearchParams {
		const q = new URLSearchParams({ limit: '50' });
		for (const key of FILTERS) {
			const value = params.get(key);
			if (!value) continue;
			// The date fields are local calendar days.
			if (key === 'since') q.set(key, new Date(`${value}T00:00:00`).toISOString());
			else if (key === 'until') q.set(key, new Date(`${value}T23:59:59.999`).toISOString());
			else q.set(key, value);
		}
		if (before) q.set('before_id', String(before));
		return q;
	}

	async function load(more = false) {
		loading = true;
		try {
			const result = await api.logs(query(more ? (next ?? undefined) : undefined));
			items = more ? [...items, ...result.items] : result.items;
			next = result.next_before_id;
			error = null;
		} catch (e) {
			error = e instanceof Error ? e.message : 'Could not load the logs.';
		} finally {
			loading = false;
			loaded = true;
		}
	}

	$effect(() => {
		if (!isAdmin(session.info?.user?.role)) return;
		void params.toString();
		void load();
	});

	$effect(() => {
		if (!isAdmin(session.info?.user?.role)) return;
		api.logComponents().then((c) => (components = c)).catch(() => {});
	});

	function applyFilters(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const q = new URLSearchParams();
		for (const [key, value] of form) if (String(value).trim() !== '') q.append(key, String(value).trim());
		goto(`?${q}`);
	}

	function asText(e: LogEntry): string {
		const head = `${dateTime(e.at)} ${e.level.toUpperCase()} ${e.component} ${e.logger}: ${e.message}`;
		return e.traceback ? `${head}\n${e.traceback}` : head;
	}

	let config = $state<LogConfig | null>(null);
	let saved = $state('');
	let configError = $state('');
	$effect(() => {
		if (!isAdmin(session.info?.user?.role)) return;
		api.logConfig().then((c) => (config = c)).catch(() => {});
	});

	async function saveConfig(event: SubmitEvent) {
		event.preventDefault();
		if (!config) return;
		saved = configError = '';
		try {
			config = await api.updateLogConfig(config);
			saved = 'Saved.';
		} catch (e) {
			configError = e instanceof Error ? e.message : 'Could not save.';
		}
	}
</script>

<div class="page-heading">
	<h2>Logs</h2>
	<button class="secondary small" disabled={loading} onclick={() => load()}>Refresh</button>
</div>
<p class="muted">
	Warnings and errors from the web server and the core worker, newest first. Secrets are removed
	before storing, but check an entry before pasting it somewhere public.
</p>

<form class="filters card" onsubmit={applyFilters} role="search" aria-label="Filter logs">
	<div class="field">
		<label for="level">Level</label>
		<Select id="level" name="level" value={params.get('level') ?? ''} options={[
			{ value: '', label: 'Warning and above' },
			{ value: 'error', label: 'Error and above' },
			{ value: 'critical', label: 'Critical' }
		]} />
	</div>
	<div class="field">
		<label for="component">Component</label>
		<Select id="component" name="component" value={params.get('component') ?? ''} options={[
			{ value: '', label: 'Any' },
			...components.map((c) => ({ value: c, label: c }))
		]} />
	</div>
	<div class="field">
		<label for="q">Contains</label>
		<input id="q" name="q" type="search" maxlength="100" value={params.get('q') ?? ''} />
	</div>
	<div class="field">
		<label for="since">From</label>
		<input id="since" name="since" type="date" value={params.get('since') ?? ''} />
	</div>
	<div class="field">
		<label for="until">To</label>
		<input id="until" name="until" type="date" value={params.get('until') ?? ''} />
	</div>
	<button type="submit">Apply</button>
</form>

{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if loaded}
	<ol class="list" aria-label="Log entries">
		{#each items as e (e.id)}
			<li class="entry" data-level={e.level}>
				<div class="line">
					<span class="level">{levelNames[e.level]}</span>
					<span class="component">{e.component}</span>
					<Hint text={e.repeat_count > 1 ? `First ${dateTime(e.at)}, last ${dateTime(e.last_at)}` : dateTime(e.at)}>
						<time class="muted small" datetime={e.last_at}>{ago(e.last_at)}</time>
					</Hint>
					{#if e.repeat_count > 1}<span class="muted small">×{e.repeat_count}</span>{/if}
					<CopyButton text={asText(e)} label="Copy this entry" />
				</div>
				<p class="message">{e.message}</p>
				<p class="muted small logger">{e.logger}</p>
				{#if e.traceback}
					<details>
						<summary>Traceback</summary>
						<pre>{e.traceback}</pre>
					</details>
				{/if}
			</li>
		{:else}
			<li class="muted">Nothing matches.</li>
		{/each}
	</ol>
	{#if next}
		<button class="secondary" disabled={loading} onclick={() => load(true)}>Load older</button>
	{/if}
{/if}

{#if config}
	<form class="retention card" onsubmit={saveConfig} aria-labelledby="retention-heading">
		<h3 id="retention-heading">How long entries are kept</h3>
		<p class="muted small">Whichever limit is reached first applies; the worker removes the rest.</p>
		<div class="row">
			<div class="field">
				<label for="days">Days</label>
				<input id="days" type="number" min="1" max="3650" bind:value={config.retention_days} required />
			</div>
			<div class="field">
				<label for="rows">Entries</label>
				<input id="rows" type="number" min="1000" max="1000000" step="1000" bind:value={config.max_rows} required />
			</div>
			<button type="submit">Save</button>
		</div>
		<p aria-live="polite" class:error={!!configError}>{configError || saved}</p>
	</form>
{/if}

<style>
	@layer components {
		.page-heading {
			display: flex;
			justify-content: space-between;
			align-items: center;
		}
		.filters,
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.9rem;
			align-items: end;
		}
		.filters,
		.retention {
			padding: 1rem;
		}
		.retention {
			display: grid;
			gap: 0.5rem;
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
			gap: 0.3rem;
			padding-block: 0.6rem;
			border-block-end: 1px solid var(--border);
		}
		.line {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: baseline;
		}
		.level {
			font-weight: 600;
		}
		.entry[data-level='error'] .level,
		.entry[data-level='critical'] .level {
			color: var(--danger, currentColor);
		}
		.message,
		.logger {
			margin: 0;
			overflow-wrap: anywhere;
		}
		.small {
			font-size: var(--text-sm);
		}
		pre {
			overflow-x: auto;
			font-size: var(--text-sm);
			margin: 0.4rem 0 0;
		}
	}
</style>
