<script lang="ts">
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Release sources: register an adapter, hand over its token once, trust or disable it.
	import { api, type ReleaseSource, type ReleaseSourceCreated, type SourceMode } from '#lib/api.ts';
	import Select from '#lib/components/Select.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	const MODES: { value: SourceMode; label: string }[] = [
		{ value: 'trusted', label: 'Trusted' },
		{ value: 'review', label: 'Review' },
		{ value: 'observe', label: 'Observe only' }
	];
	const admin = $derived(isAdmin(session.info?.user?.role));

	let sources = $state<ReleaseSource[]>([]);
	let newMode = $state<SourceMode>('review');
	let error = $state<string | null>(null);
	let issued = $state<{ source: ReleaseSourceCreated; rotated: boolean } | null>(null);
	let tokenPanel = $state<HTMLDivElement>();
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
		if (isStaff(session.info?.user?.role)) reload();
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
				newMode
			);
			issued = { source, rotated: false };
			formEl.reset();
			newMode = 'review';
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

	$effect(() => {
		if (issued) tokenPanel?.scrollIntoView({ block: 'center' });
	});
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		{#if error}<p class="error" role="alert">{error}</p>{/if}

		{#if admin && issued}
			<div class="card issued stack" bind:this={tokenPanel}>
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

		{#if admin}<section class="card stack add-source" aria-labelledby="add-heading">
			<h2 id="add-heading">Add a source</h2>
			<p class="muted">
				A source is an adapter that reports releases from a tracker (release source contract
				1.x). Its mode says what its releases may do:
			</p>
			<ul class="modes muted">
				<li><strong>Trusted:</strong> recorded, and they complete claims at once.</li>
				<li><strong>Review:</strong> each one waits in the review queue until a manager confirms it.</li>
				<li>
					<strong>Observe only:</strong> recorded and shown on Releases, but they never complete a
					claim and never go to review (for cross-posts and archives). What can't be matched is
					kept as ignored, with its reason.
				</li>
			</ul>
			<form class="source-form" onsubmit={create}>
				<div class="field">
					<label for="source-name">ID</label>
					<input id="source-name" name="name" required pattern="[a-z0-9][a-z0-9\-]{'{0,31}'}"
						maxlength="32" autocomplete="off" aria-describedby="source-name-hint" />
					<small id="source-name-hint" class="muted">Lowercase letters, digits, dashes.</small>
				</div>
				<div class="field">
					<label for="source-label">Name</label>
					<input id="source-label" name="label" required maxlength="80" autocomplete="off" />
				</div>
				<div class="field">
					<label for="source-mode">Mode</label>
					<Select id="source-mode" bind:value={newMode} options={MODES} />
				</div>
				<button type="submit">Create and show token</button>
			</form>
		</section>{/if}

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
								<th scope="col">Mode</th>
								<th scope="col">Enabled</th>
								{#if admin}<th scope="col"><span class="visually-hidden">Actions</span></th>{/if}
							</tr>
						</thead>
						<tbody>
							{#each sources as s (s.id)}
								<tr class:disabled={!s.enabled}>
									<th scope="row">{s.label} <span class="muted">({s.name})</span></th>
									<td data-label="Last update">
										<Hint text={dateTime(s.last_batch_at)}>{ago(s.last_batch_at)}</Hint>
										{#if s.last_batch_size !== null}<span class="muted">· {s.last_batch_size} items</span>{/if}
									</td>
									<td data-label="Sightings">
										{s.sightings}
										{#if s.unresolved}· <a href={`/releases/review?source=${s.id}`}>{s.unresolved} need review</a>{/if}
										{#if s.ignored}· <a href={`/releases/review?source=${s.id}&status=ignored`}>{s.ignored} ignored</a>{/if}
										{#if s.pending}<span class="muted">· {s.pending} waiting</span>{/if}
									</td>
									<td data-label="Mode">
										{#if admin}
										<Select id={`mode-${s.id}`} value={s.mode} options={MODES} aria-label={`${s.label} mode`}
											onchange={(value) => act(() => api.updateSource(s.id, { mode: value as SourceMode }))} />
										{:else}{MODES.find((mode) => mode.value === s.mode)?.label}{/if}
									</td>
									<td data-label="Enabled">
										{#if admin}
										<input type="checkbox" checked={s.enabled} aria-label={`${s.label} enabled`}
											onchange={(e) => act(() => api.updateSource(s.id, { enabled: e.currentTarget.checked }))} />
										{:else}{s.enabled ? 'Yes' : 'No'}{/if}
									</td>
									{#if admin}<td class="actions">
										<button class="secondary small" onclick={() => rotate(s)}>New token</button>
									</td>{/if}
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
	@layer components {
		main {
			display: grid;
			gap: 1.25rem;
		}
		h1 {
			margin-block-end: 0;
		}
		h2 {
			margin-block: 0 0.5rem;
			font-size: var(--text-lg);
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
			min-width: min(100%, 18rem);
			font-family: ui-monospace, monospace;
		}
		.add-source {
			container-type: inline-size;
		}
		.source-form {
			display: grid;
			gap: 0.75rem;
			justify-items: start;
		}
		.source-form .field {
			justify-self: stretch;
			min-inline-size: 0;
		}
		@container (width >= 42rem) {
			.source-form {
				grid-template-columns: auto minmax(0, 1fr) auto auto;
				row-gap: 0.25rem;
			}
			.source-form .field {
				grid-row: 1 / span 3;
				grid-template-rows: subgrid;
			}
			.source-form button[type='submit'] {
				grid-area: 2 / 4;
				align-self: stretch;
			}
		}
		.modes {
			margin: 0;
			padding-inline-start: 1.2rem;
			display: grid;
			gap: 0.2rem;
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
			font-size: var(--text-sm);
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
	}
</style>
