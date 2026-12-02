<script lang="ts">
	// Release sources: register an adapter, hand over its token once, trust or disable it.
	import { api, type ReleaseSource, type ReleaseSourceCreated } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	let sources = $state<ReleaseSource[]>([]);
	let error = $state<string | null>(null);
	let issued = $state<{ source: ReleaseSourceCreated; rotated: boolean } | null>(null);
	let copyStatus = $state('');
	let copyTimer: ReturnType<typeof setTimeout> | undefined;

	async function reload() {
		try {
			sources = await api.sources();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	async function act(fn: () => Promise<unknown>) {
		error = null;
		try {
			await fn();
			await reload();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function create(event: SubmitEvent) {
		event.preventDefault();
		const formEl = event.currentTarget as HTMLFormElement;
		const form = new FormData(formEl);
		act(async () => {
			const source = await api.createSource(
				String(form.get('name')),
				String(form.get('label')),
				form.get('trusted') === 'on'
			);
			issued = { source, rotated: false };
			formEl.reset();
		});
	}

	function rotate(s: ReleaseSource) {
		act(async () => {
			issued = { source: await api.rotateSourceToken(s.id), rotated: true };
		});
	}

	async function copyToken() {
		if (!issued) return;
		clearTimeout(copyTimer);
		copyStatus = '';
		try {
			await navigator.clipboard.writeText(issued.source.token);
			requestAnimationFrame(() => (copyStatus = 'Copied'));
		} catch {
			requestAnimationFrame(() => (copyStatus = 'Copy failed; select the token and copy it'));
		}
		copyTimer = setTimeout(() => (copyStatus = ''), 2500);
	}
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	{#if session.info?.user?.role !== 'manager'}
		<p class="error">Managers only.</p>
	{:else}
		{#if error}<p class="error" role="alert">{error}</p>{/if}

		{#if issued}
			<div class="card issued stack">
				<p>
					<strong>
						{issued.rotated ? 'New token' : 'Token'} for {issued.source.label}
					</strong>
				</p>
				<p class="muted">
					Put it in the adapter's configuration. It is shown only now.
					{#if issued.rotated}The old token stopped working.{/if}
				</p>
				<div class="row">
					<input id="token" readonly value={issued.source.token} aria-label="Source token"
						onfocus={(e) => e.currentTarget.select()} />
					<button type="button" onclick={copyToken}>Copy token</button>
					<span role="status" class="muted">{copyStatus}</span>
					<button type="button" class="secondary" onclick={() => (issued = null)}>Done</button>
				</div>
			</div>
		{/if}

		<section class="card stack" aria-labelledby="add-heading">
			<h2 id="add-heading">Add a source</h2>
			<p class="muted">
				A source is an adapter that reports releases from a tracker (release source contract
				1.0). Only trusted sources complete claims; every enabled source counts toward
				"already released".
			</p>
			<form class="row" onsubmit={create}>
				<div class="field">
					<label for="source-name">ID</label>
					<input id="source-name" name="name" required pattern="[a-z0-9][a-z0-9\-]{'{0,31}'}"
						maxlength="32" autocomplete="off" aria-describedby="source-name-hint" />
					<small id="source-name-hint" class="muted">Lowercase letters, digits, dashes.</small>
				</div>
				<div class="field grow">
					<label for="source-label">Name</label>
					<input id="source-label" name="label" required maxlength="80" autocomplete="off" />
				</div>
				<label class="inline"><input type="checkbox" name="trusted" /> Trusted</label>
				<button type="submit">Create and show token</button>
			</form>
		</section>

		<section aria-labelledby="sources-heading">
			<h2 id="sources-heading">Sources</h2>
			{#if sources.length === 0}
				<p class="muted">No sources yet.</p>
			{:else}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="sources-heading">
					<table>
						<thead>
							<tr>
								<th scope="col">Source</th>
								<th scope="col">Last update</th>
								<th scope="col">Sightings</th>
								<th scope="col">Trusted</th>
								<th scope="col">Enabled</th>
								<th scope="col"><span class="visually-hidden">Actions</span></th>
							</tr>
						</thead>
						<tbody>
							{#each sources as s (s.id)}
								<tr class:disabled={!s.enabled}>
									<th scope="row">{s.label} <span class="muted">({s.name})</span></th>
									<td data-label="Last update" title={dateTime(s.last_batch_at)}>
										{ago(s.last_batch_at)}
										{#if s.last_batch_size !== null}<span class="muted">· {s.last_batch_size} items</span>{/if}
									</td>
									<td data-label="Sightings">
										{s.sightings}
										{#if s.unresolved}· <a href={`/releases?source=${s.id}`}>{s.unresolved} need review</a>{/if}
										{#if s.pending}<span class="muted">· {s.pending} waiting</span>{/if}
									</td>
									<td data-label="Trusted">
										<input type="checkbox" checked={s.trusted} aria-label={`${s.label} may complete claims`}
											onchange={(e) => act(() => api.updateSource(s.id, { trusted: e.currentTarget.checked }))} />
									</td>
									<td data-label="Enabled">
										<input type="checkbox" checked={s.enabled} aria-label={`${s.label} enabled`}
											onchange={(e) => act(() => api.updateSource(s.id, { enabled: e.currentTarget.checked }))} />
									</td>
									<td class="actions">
										<button class="secondary small" onclick={() => rotate(s)}>New token</button>
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}
		</section>
	{/if}
</main>

<style>
	main {
		max-width: 72rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 3rem;
		display: grid;
		gap: 1.25rem;
	}
	h1 {
		margin-block-end: 0;
	}
	h2 {
		margin-block: 0 0.5rem;
		font-size: 1.15rem;
	}
	p {
		margin: 0;
	}
	.issued {
		border-left: 4px solid var(--accent);
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		align-items: end;
	}
	.row input[readonly] {
		flex: 1;
		min-width: 18rem;
		font-family: ui-monospace, monospace;
	}
	.grow {
		flex: 1;
		min-width: 14rem;
	}
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
		padding-block-end: 0.45rem;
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
		padding: 0.55rem 0.8rem;
		border-bottom: 1px solid var(--border);
	}
	thead th {
		font-size: 0.85rem;
		color: var(--muted);
	}
	tr.disabled th,
	tr.disabled td[data-label] {
		color: var(--muted);
	}
	.actions {
		text-align: end;
	}
	button.small {
		padding: 0.2rem 0.6rem;
		font-size: 0.9rem;
	}
	.visually-hidden {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	@container (width < 640px) {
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
			padding-block: 0.4rem;
			border-bottom: 1px solid var(--border);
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
		.actions {
			text-align: start;
		}
	}
</style>
