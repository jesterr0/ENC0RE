<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	// Tools (docs/scope/tools.md): the group's tools with downloads, versions and
	// changelogs. Members tick "I'm up to date"; managers publish releases.
	import { tick } from 'svelte';
	import { page } from '$app/state';
	import { api, type ToolCounts, type ToolInfo, type ToolRelease, type ToolsPage } from '#lib/api.ts';
	import ReleaseDialog from '#lib/ReleaseDialog.svelte';
	import ToolDialog from '#lib/ToolDialog.svelte';
	import CopyButton from '#lib/CopyButton.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import { dateTime, fileSize } from '#lib/format.ts';
	import { session } from '#lib/session.svelte.ts';

	const manager = $derived(isStaff(session.info?.user?.role));
	let data = $state<ToolsPage | null>(null);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);
	let q = $state('');
	let busy = $state(false);
	let toolDialog = $state<ToolDialog | null>(null);
	let releaseDialog = $state<ReleaseDialog | null>(null);
	// What the delete dialog removes.
	let deleting = $state<{ tool: ToolInfo; release: ToolRelease | null } | null>(null);
	let deleteOpen = $state(false);

	const acks = $derived(!!data?.acknowledgments);
	const importantOutdated = $derived(
		data && acks ? data.tools.filter((t) => !t.up_to_date && t.releases[0]?.important) : []
	);

	// The apps some tool here has a plugin for, and the address each app asks for.
	const pluginApps = $derived([
		...new Set(data?.tools.flatMap((t) => t.releases.flatMap((r) => r.files.flatMap((f) => f.plugin?.app ?? []))) ?? [])
	]);
	const repository = $derived(`${page.url.origin}/api/v1/plugins.json`);

	async function load() {
		try {
			data = await api.tools(q.trim());
			error = null;
			setCounts(data);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	// The nav badge reads the session; keep it in step without reloading it.
	function setCounts(c: ToolCounts) {
		if (!session.info || q.trim()) return; // a search shows only some tools
		session.info.tools_outdated = c.outdated;
		session.info.tools_important_outdated = c.important_outdated;
	}

	let scrolled = false;
	$effect(() => {
		load().then(async () => {
			// A link such as /tools#tool-3 (from an announcement) lands on that tool.
			if (scrolled || !page.url.hash) return;
			scrolled = true;
			await tick();
			document.getElementById(page.url.hash.slice(1))?.scrollIntoView();
		});
	});

	let searchTimer: ReturnType<typeof setTimeout> | undefined;
	function onSearch() {
		clearTimeout(searchTimer);
		searchTimer = setTimeout(load, 250);
	}

	async function run(fn: () => Promise<unknown>, done?: string) {
		busy = true;
		notice = null;
		try {
			await fn();
			if (done) notice = done;
		} catch (e) {
			error = (e as Error).message;
			// A newer release came out meanwhile: show it.
			await load();
		} finally {
			busy = false;
		}
	}

	function setAck(tool: ToolInfo, acked: boolean) {
		return run(async () => {
			const counts = await api.ackTool(tool.id, tool.releases[0]?.id ?? null, acked);
			tool.up_to_date = acked;
			// Managers see "N of M up to date", which this tick just changed.
			if (manager) return load();
			if (data) {
				data.outdated = counts.outdated;
				data.important_outdated = counts.important_outdated;
				setCounts(counts);
			}
		});
	}

	function ackAll() {
		if (!data) return;
		const shown: Record<number, number> = {};
		for (const t of data.tools) if (!t.up_to_date && t.releases[0]) shown[t.id] = t.releases[0].id;
		return run(async () => {
			await api.ackAllTools(shown);
			await load();
		}, 'Marked up to date.');
	}

	function move(index: number, by: -1 | 1) {
		if (!data) return;
		const ids = data.tools.map((t) => t.id);
		[ids[index], ids[index + by]] = [ids[index + by], ids[index]];
		return run(async () => {
			await api.orderTools(ids);
			await load();
		});
	}

	function askDelete(tool: ToolInfo, release: ToolRelease | null = null) {
		deleting = { tool, release };
		deleteOpen = true;
	}

	function remove() {
		const target = deleting;
		if (!target) return;
		deleteOpen = false;
		return run(async () => {
			if (target.release) await api.deleteToolRelease(target.release.id);
			else await api.deleteTool(target.tool.id);
			await load();
		}, target.release ? `Deleted ${target.tool.name} ${target.release.version}.` : `Deleted ${target.tool.name}.`);
	}
</script>

{#snippet downloads(release: ToolRelease)}
	{#if release.files.length}
		<ul class="files" aria-label={`Files of ${release.version}`}>
			{#each release.files as file (file.id)}
				<li>
					<a href={`/api/tools/files/${file.id}`} download={file.name}>{file.name}</a>
					<span class="muted">
						{fileSize(file.size)}{#if file.plugin}{` · ${file.plugin.app} plugin${file.plugin.platform ? ` for ${file.plugin.platform}` : ''}`}{/if}
					</span>
				</li>
			{/each}
		</ul>
	{/if}
{/snippet}

<main class="stack tools-page">
	<div class="page-head">
		<h1>Tools</h1>
		{#if manager && data}
			<button type="button" onclick={() => toolDialog?.open()}
				disabled={data.tools.length >= data.limits.tools}>Add a tool</button>
		{/if}
	</div>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if notice}<p class="ok" role="status">{notice}</p>{/if}

	{#if importantOutdated.length}
		<section class="tools-important card" aria-labelledby="important-heading">
			<h2 id="important-heading">Important updates</h2>
			<ul>
				{#each importantOutdated as t (t.id)}
					<li>
						<a href={`#tool-${t.id}`}>{t.name} {t.releases[0].version}</a>
						{#if t.download_url}
							· <a href={t.download_url} rel="noopener noreferrer" target="_blank">Download</a>
						{/if}
						<button type="button" class="secondary small" disabled={busy} onclick={() => setAck(t, true)}
							>I'm up to date</button>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	{#if pluginApps.length}
		<section class="card stack plugins" aria-labelledby="plugins-heading">
			<h2 id="plugins-heading">Install the plugins in {pluginApps.join(', ')}</h2>
			<p>
				Add this address as a plugin repository there, with a read-only token from
				<a href="/account#tokens-heading">Account → API tokens</a>. It then installs them and says when there is an update.
			</p>
			<p class="address"><code>{repository}</code> <CopyButton text={repository} label="Copy the address" /></p>
		</section>
	{/if}

	<div class="toolbar">
		<div class="field search">
			<label for="tools-q" class="visually-hidden">Search tools</label>
			<input id="tools-q" type="search" placeholder="Search names, descriptions and changelogs"
				bind:value={q} oninput={onSearch} maxlength="200" />
		</div>
		{#if acks && data && data.outdated > 0 && !q.trim()}
			<span class="muted">{data.outdated} not confirmed</span>
			<button type="button" class="secondary" disabled={busy} onclick={ackAll}>Mark all up to date</button>
		{/if}
	</div>

	{#if !data && !error}
		<p class="muted">Loading…</p>
	{:else if data && !data.tools.length}
		<p class="muted">
			{q.trim() ? 'No tool matches.' : manager ? 'No tools yet. Add the first one.' : 'No tools yet.'}
		</p>
	{:else if data}
		{#each data.tools as tool, i (tool.id)}
			{@const latest = tool.releases[0] ?? null}
			<article class="card stack tool" id={`tool-${tool.id}`} data-tool={tool.id}
				class:outdated={acks && !tool.up_to_date}>
				<div class="tool-head">
					<h2>{tool.name}</h2>
					{#if latest}<span class="version">{latest.version}</span>{/if}
					{#if latest?.important}<span class="tool-important-badge">Important</span>{/if}
					<span class="spacer"></span>
					{#if tool.download_url}
						<a class="download" href={tool.download_url} rel="noopener noreferrer" target="_blank">Download</a>
					{/if}
				</div>
				{#if tool.description_html}
					<div class="markdown">{@html tool.description_html}</div>
				{/if}

				{#if latest}
					<section class="release" aria-label={`${tool.name} ${latest.version}`}>
						<p class="subtle meta">
							{latest.version} · {dateTime(latest.created_at)}{#if latest.author}{` · by ${latest.author}`}{/if}
							{#if latest.edited_at}{` · edited ${dateTime(latest.edited_at)}`}{/if}
						</p>
						<div class="markdown">{@html latest.changelog_html}</div>
						{@render downloads(latest)}
					</section>
				{:else}
					<p class="muted">No release yet.</p>
				{/if}

				<div class="tool-foot">
					{#if acks && latest}
						<label class="inline ack">
							<input type="checkbox" checked={tool.up_to_date} disabled={busy}
								onchange={(e) => setAck(tool, e.currentTarget.checked)} />
							I'm up to date ({latest.version})
						</label>
					{/if}
					{#if manager && acks && latest}
						<span class="muted">{tool.up_to_date_count} of {data.member_count} members up to date</span>
					{/if}
				</div>

				{#if tool.releases.length > 1}
					<details class="history">
						<summary>History ({tool.releases.length - 1} earlier)</summary>
						{#each tool.releases.slice(1) as r (r.id)}
							<section class="release" aria-label={`${tool.name} ${r.version}`}>
								<p class="subtle meta">
									<strong>{r.version}</strong> · {dateTime(r.created_at)}{#if r.author}{` · by ${r.author}`}{/if}
									{#if r.important}<span class="tool-important-badge">Important</span>{/if}
									{#if manager}
										<button type="button" class="secondary small" onclick={() => releaseDialog?.open(tool, r)}
											aria-label={`Edit ${r.version}`}>Edit</button>
										<button type="button" class="secondary small danger" onclick={() => askDelete(tool, r)}
											aria-label={`Delete ${r.version}`}>Delete</button>
									{/if}
								</p>
								<div class="markdown">{@html r.changelog_html}</div>
								{@render downloads(r)}
							</section>
						{/each}
					</details>
				{/if}

				{#if manager}
					<div class="manage">
						<button type="button" onclick={() => releaseDialog?.open(tool)}>New release</button>
						{#if latest}
							<button type="button" class="secondary" onclick={() => releaseDialog?.open(tool, latest)}
								>Edit {latest.version}</button>
						{/if}
						<button type="button" class="secondary" onclick={() => toolDialog?.open(tool)}>Edit tool</button>
						{#if !q.trim()}
							<button type="button" class="secondary" disabled={busy || i === 0} onclick={() => move(i, -1)}
								aria-label={`Move ${tool.name} up`}>Up</button>
							<button type="button" class="secondary" disabled={busy || i === data.tools.length - 1}
								onclick={() => move(i, 1)} aria-label={`Move ${tool.name} down`}>Down</button>
						{/if}
						{#if latest}
							<button type="button" class="secondary danger" onclick={() => askDelete(tool, latest)}
								>Delete {latest.version}</button>
						{/if}
						<button type="button" class="secondary danger" onclick={() => askDelete(tool)}>Delete tool</button>
					</div>
				{/if}
			</article>
		{/each}
	{/if}
</main>

{#if data}
	<ToolDialog bind:this={toolDialog} limits={data.limits} onsaved={load} />
	<ReleaseDialog bind:this={releaseDialog} limits={data.limits} onsaved={load} />
{/if}

<Modal bind:open={deleteOpen}
	title={deleting?.release ? `Delete ${deleting.tool.name} ${deleting.release.version}?` : `Delete ${deleting?.tool.name ?? ''}?`}
	onclosed={() => (deleting = null)}>
	<p>
		{#if deleting?.release}
			{deleting.release === deleting.tool.releases[0] && deleting.tool.releases.length > 1
				? `${deleting.tool.releases[1].version} becomes the newest release again. `
				: ''}Members' confirmations of this release are removed. An announcement already sent stays sent.
		{:else if deleting}
			Its {deleting.tool.releases.length} release{deleting.tool.releases.length === 1 ? '' : 's'} and every
			member's confirmation go with it.
		{/if}
	</p>
	<div class="row-end">
		<button type="button" class="secondary" data-autofocus onclick={() => (deleteOpen = false)}>Keep it</button>
		<button type="button" class="danger" onclick={remove}>Delete</button>
	</div>
</Modal>

<style>
	@layer components {
		h1,
		h2,
		p {
			margin: 0;
		}
		.page-head,
		.toolbar,
		.tool-head,
		.tool-foot,
		.manage {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem 0.75rem;
			align-items: center;
		}
		.page-head {
			justify-content: space-between;
		}
		.search {
			flex: 1;
			min-width: 14rem;
		}
		.search input {
			width: 100%;
		}
		.tool-head h2 {
			font-size: var(--text-lg);
		}
		.plugins h2 {
			font-size: var(--text-lg);
		}
		.address {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem;
			align-items: center;
		}
		.address code {
			overflow-wrap: anywhere;
		}
		.files {
			display: grid;
			gap: 0.25rem;
			margin: 0.5rem 0 0;
			padding: 0;
			list-style: none;
			font-size: var(--text-sm);
		}
		.files a {
			overflow-wrap: anywhere;
		}
		.version {
			color: var(--muted);
			font-variant-numeric: tabular-nums;
		}
		.spacer {
			flex: 1;
		}
		.download {
			padding: 0.3rem 0.75rem;
			border-radius: var(--radius-lg);
			background: var(--button);
			color: var(--button-text);
			font-size: var(--text-sm);
			font-weight: 500;
			text-decoration: none;
		}
		.tool.outdated {
			border-inline-start: 4px solid var(--accent);
		}
		.tool-important-badge {
			display: inline-block;
			padding: 0 0.45em;
			border: 1px solid var(--danger);
			border-radius: 999px;
			color: var(--danger);
			font-size: var(--text-xs);
			white-space: nowrap;
		}
		.release {
			display: grid;
			gap: 0.35rem;
		}
		.meta {
			display: flex;
			flex-wrap: wrap;
			gap: 0.35rem;
			align-items: center;
			font-size: var(--text-sm);
		}
		.history summary {
			cursor: pointer;
			color: var(--muted);
		}
		.history .release {
			margin-block-start: 0.75rem;
			padding-block-start: 0.75rem;
			border-top: 1px solid var(--border);
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		.tools-important {
			border-inline-start: 4px solid var(--danger);
		}
		.tools-important h2 {
			font-size: var(--text-base);
			margin-block-end: 0.4rem;
		}
		.tools-important ul {
			display: grid;
			gap: 0.4rem;
			margin: 0;
			padding: 0;
			list-style: none;
		}
		.tools-important li {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem;
			align-items: center;
		}
		button.small {
			padding: 0.1rem 0.55rem;
			font-size: var(--text-xs);
		}
		button.danger:not(.secondary) {
			background: var(--danger);
			color: var(--bg);
		}
		button.secondary.danger {
			color: var(--danger);
		}
	}
</style>
