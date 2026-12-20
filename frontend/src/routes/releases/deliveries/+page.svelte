<script lang="ts">
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import { Button } from '#lib/components/ui/button/index.ts';
	// Completion consumers (contract 2.0): programs that poll for events with a
	// token, and their deliveries: what reached them and what failed.
	import { api, type ConsumerCreated, type ConsumerInfo, type Delivery } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	// In the contract's order (docs/reference/contracts/completion-event.md).
	const EVENT_GROUPS: { title: string; events: { type: string; label: string }[] }[] = [
		{
			title: 'Claims',
			events: [
				{ type: 'claim.completed', label: 'Completed' },
				{ type: 'claim.created', label: 'Created' },
				{ type: 'claim.canceled', label: 'Canceled' },
				{ type: 'claim.expired', label: 'Expired' },
				{ type: 'claim.renewed', label: 'Renewed or extended' }
			]
		},
		{
			title: 'Announcements',
			events: [
				{ type: 'tool.released', label: 'Tool released' },
				{ type: 'forum.topic_published', label: 'Forum topic published' },
				{ type: 'request.opened', label: 'Tracker request opened' }
			]
		},
		{
			title: 'Staff only',
			events: [
				{ type: 'ops.error', label: 'Worker task failing' },
				{ type: 'ops.claim_review', label: 'Sighting needs review' },
				{ type: 'ops.review_summary', label: 'Many sightings need review' },
				{ type: 'ops.points_report', label: 'Weekly points report' }
			]
		}
	];
	const EVENT_ORDER = EVENT_GROUPS.flatMap((g) => g.events.map((e) => e.type));
	const admin = $derived(isAdmin(session.info?.user?.role));

	let consumers = $state<ConsumerInfo[]>([]);
	let failed = $state<Delivery[]>([]);
	let waiting = $state<Delivery[]>([]);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);
	let newEvents = $state<string[]>(['claim.completed']);
	let editing = $state<{ name: string; label: string; events: string[] } | null>(null);
	let issued = $state<{ consumer: ConsumerCreated; rotated: boolean } | null>(null);
	let tokenPanel = $state<HTMLDivElement>();
	let copyStatus = $state('');
	let copyTimer: ReturnType<typeof setTimeout> | undefined;
	let removing = $state<ConsumerInfo | null>(null);
	let removeOpen = $state(false);

	async function reload() {
		try {
			[consumers, failed, waiting] = await Promise.all([
				api.consumers(),
				api.deliveries('failed'),
				api.deliveries('pending')
			]);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		if (isStaff(session.info?.user?.role)) reload();
	});

	async function act(fn: () => Promise<unknown>): Promise<boolean> {
		error = null;
		notice = null;
		try {
			await fn();
			await reload();
			return true;
		} catch (e) {
			error = (e as Error).message;
			return false;
		}
	}

	function toggle(list: string[], type: string, on: boolean): string[] {
		const next = on ? [...list, type] : list.filter((t) => t !== type);
		return EVENT_ORDER.filter((t) => next.includes(t));
	}

	function labelOf(type: string): string {
		for (const g of EVENT_GROUPS) {
			const found = g.events.find((e) => e.type === type);
			if (found) return g.title === 'Claims' ? `Claim ${found.label.toLowerCase()}` : found.label;
		}
		return type;
	}

	function create(event: SubmitEvent) {
		event.preventDefault();
		const formEl = event.currentTarget as HTMLFormElement;
		const form = new FormData(formEl);
		act(async () => {
			const consumer = await api.createConsumer(
				String(form.get('name')),
				String(form.get('label')),
				newEvents
			);
			issued = { consumer, rotated: false };
			formEl.reset();
			newEvents = ['claim.completed'];
		});
	}

	async function saveEdit(event: SubmitEvent) {
		event.preventDefault();
		if (!editing) return;
		const { name, label, events } = editing;
		if (await act(() => api.updateConsumer(name, { label, events }))) editing = null;
	}

	function rotate(c: ConsumerInfo) {
		act(async () => {
			issued = { consumer: await api.rotateConsumerToken(c.name), rotated: true };
		});
	}

	async function copyToken() {
		if (!issued) return;
		clearTimeout(copyTimer);
		copyStatus = '';
		try {
			await navigator.clipboard.writeText(issued.consumer.token);
			requestAnimationFrame(() => (copyStatus = 'Copied'));
		} catch {
			requestAnimationFrame(() => (copyStatus = 'Copy failed; select the token and copy it'));
		}
		copyTimer = setTimeout(() => (copyStatus = ''), 2500);
	}

	async function remove() {
		if (!removing) return;
		const name = removing.name;
		if (await act(() => api.deleteConsumer(name))) {
			removeOpen = false;
			notice = `Deleted consumer ${name}.`;
		}
	}

	async function retry(d: Delivery) {
		if (await act(() => api.retryDelivery(d.id))) {
			notice = `Retrying delivery to ${d.consumer}. It goes out the next time the consumer asks for events.`;
		}
	}

	function failing(c: ConsumerInfo): boolean {
		return (
			!!c.last_error_at &&
			(!c.last_success_at || new Date(c.last_error_at) > new Date(c.last_success_at))
		);
	}

	$effect(() => {
		if (issued) tokenPanel?.scrollIntoView({ block: 'center' });
	});
</script>

{#snippet eventPicker(selected: string[], change: (next: string[]) => void, prefix: string)}
	<div class="groups">
		{#each EVENT_GROUPS as group (group.title)}
			<fieldset>
				<legend>{group.title}</legend>
				{#each group.events as e (e.type)}
					<label class="check" for={`${prefix}-${e.type}`}>
						<input type="checkbox" id={`${prefix}-${e.type}`} checked={selected.includes(e.type)}
							onchange={(ev) => change(toggle(selected, e.type, ev.currentTarget.checked))} />
						{e.label}
					</label>
				{/each}
			</fieldset>
		{/each}
	</div>
{/snippet}

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if notice}<p class="ok" role="status">{notice}</p>{/if}

		{#if admin && issued}
			<div class="card issued stack" bind:this={tokenPanel}>
				<p>
					<strong>{issued.rotated ? 'New token' : 'Token'} for {issued.consumer.label}</strong>
				</p>
				<p class="muted">
					Put it in the consumer's configuration. It is shown only now.
					{#if issued.rotated}The old token stopped working.{/if}
				</p>
				<div class="row">
					<input readonly value={issued.consumer.token} aria-label="Consumer token"
						onfocus={(e) => e.currentTarget.select()} />
					<button type="button" onclick={copyToken}>Copy token</button>
					<span role="status" class="muted">{copyStatus}</span>
					<button type="button" class="secondary" onclick={() => (issued = null)}>Done</button>
				</div>
			</div>
		{/if}

		{#if admin}
			<section class="card stack" aria-labelledby="add-heading">
				<h2 id="add-heading">Add a consumer</h2>
				<p class="muted">
					A consumer is a program that acts on events: it posts completions to a tracker, announces
					to a chat room or alerts staff. It runs on its own and asks for its events with the token
					shown after you create it (completion consumer contract 2.0). It receives events from now
					on, not earlier ones.
				</p>
				<form class="stack" onsubmit={create}>
					<div class="names">
						<div class="field">
							<label for="consumer-name">ID</label>
							<input id="consumer-name" name="name" required pattern="[a-z0-9][a-z0-9\-]{'{0,31}'}"
								maxlength="32" autocomplete="off" aria-describedby="consumer-name-hint" />
							<small id="consumer-name-hint" class="muted">Lowercase letters, digits, dashes.</small>
						</div>
						<div class="field">
							<label for="consumer-label">Name</label>
							<input id="consumer-label" name="label" required maxlength="80" autocomplete="off" />
						</div>
					</div>
					{@render eventPicker(newEvents, (next) => (newEvents = next), 'new')}
					<p class="muted small">
						Staff-only events can include internal details: send them only to a private staff
						channel.
					</p>
					<div>
						<button type="submit" disabled={newEvents.length === 0}>Create and show token</button>
					</div>
				</form>
			</section>
		{/if}

		<section aria-labelledby="consumers-heading" class="stack">
			<h2 id="consumers-heading">Consumers</h2>
			<p class="muted">A failed delivery never reopens a claim.</p>
			{#if consumers.length === 0}
				<p class="muted">No consumers yet.</p>
			{:else}
				<ul class="list">
					{#each consumers as c (c.name)}
						<li class="card stack" class:disabled={!c.enabled}>
							<div class="head">
								<span><strong>{c.label}</strong> <span class="muted">({c.name})</span></span>
								{#if !c.enabled}<span class="badge">paused</span>
								{:else if !c.has_token}<span class="badge bad">needs a token</span>
								{:else if failing(c)}<span class="badge bad">failing</span>
								{:else if !c.last_poll_at}<span class="badge">never connected</span>
								{:else}<span class="badge">ok</span>{/if}
							</div>
							<p class="muted small">
								Last asked for events <Hint text={dateTime(c.last_poll_at)}>{ago(c.last_poll_at)}</Hint>
								· last success <Hint text={dateTime(c.last_success_at)}>{ago(c.last_success_at)}</Hint>
								· {c.delivered} delivered · {c.pending} waiting · {c.failed} failed
							</p>
							<p class="small">{c.events.map(labelOf).join(', ')}</p>
							{#if c.last_error}
								<p class="error small">Last error ({ago(c.last_error_at)}): {c.last_error}</p>
							{/if}
							{#if !c.enabled}
								<p class="muted small">Its events wait and go out once it is enabled again.</p>
							{/if}
							{#if admin}
								{#if editing?.name === c.name}
									<form class="stack edit" onsubmit={saveEdit}>
										<div class="field">
											<label for={`label-${c.name}`}>Name</label>
											<input id={`label-${c.name}`} required maxlength="80" bind:value={editing.label} />
										</div>
										{@render eventPicker(editing.events, (next) => { if (editing) editing.events = next; }, c.name)}
										<p class="muted small">A newly chosen event type starts with events from now on.</p>
										<div class="row">
											<button type="submit" disabled={editing.events.length === 0}>Save</button>
											<button type="button" class="secondary" onclick={() => (editing = null)}>Cancel</button>
										</div>
									</form>
								{:else}
									<div class="row">
										<button class="secondary small"
											onclick={() => (editing = { name: c.name, label: c.label, events: [...c.events] })}>Edit</button>
										<button class="secondary small"
											onclick={() => act(() => api.updateConsumer(c.name, { enabled: !c.enabled }))}>
											{c.enabled ? 'Pause' : 'Enable'}</button>
										<button class="secondary small" onclick={() => rotate(c)}>New token</button>
										<button class="secondary small danger"
											onclick={() => { removing = c; removeOpen = true; }}>Delete</button>
									</div>
								{/if}
							{/if}
						</li>
					{/each}
				</ul>
			{/if}
		</section>

		{#each [{ title: 'Failed deliveries', id: 'failed', rows: failed, empty: 'No failed deliveries.' }, { title: 'Waiting to retry', id: 'waiting', rows: waiting, empty: 'Nothing waiting.' }] as group (group.id)}
			<section aria-labelledby={`${group.id}-heading`} class="stack">
				<h2 id={`${group.id}-heading`}>{group.title}</h2>
				{#if group.rows.length === 0}
					<p class="muted">{group.empty}</p>
				{:else}
					<ul class="list">
						{#each group.rows as d (d.id)}
							<li class="card">
								<div class="head">
									<span>
										<strong>{d.title ?? labelOf(d.event_type)}</strong>
										<span class="muted">→ {d.consumer} · {d.attempts} attempt{d.attempts === 1 ? '' : 's'}</span>
									</span>
									<button class="secondary small" onclick={() => retry(d)}>Retry now</button>
								</div>
								<p class="muted small">
									<code>{d.event_type}</code> {d.event_id} · {ago(d.created_at)}
									{#if d.status === 'pending'}· next attempt {ago(d.next_attempt_at)}{/if}
								</p>
								{#if d.last_error}<p class="error small">{d.last_error}</p>{/if}
							</li>
						{/each}
					</ul>
				{/if}
			</section>
		{/each}
	{/if}
</main>

<Modal bind:open={removeOpen} title={`Delete ${removing?.label ?? 'consumer'}?`} onclosed={() => (removing = null)}>
	<p class="muted">
		Its token stops working, and its waiting and failed deliveries are removed. The events
		themselves stay.
	</p>
	<div class="row end">
		<Button variant="outline" data-autofocus onclick={() => (removeOpen = false)}>Cancel</Button>
		<Button variant="destructive" onclick={remove}>Delete consumer</Button>
	</div>
</Modal>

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
			margin: 0;
			font-size: var(--text-lg);
		}
		p {
			margin: 0;
		}
		.list {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.6rem;
		}
		.head {
			display: flex;
			justify-content: space-between;
			align-items: center;
			gap: 0.75rem;
			flex-wrap: wrap;
		}
		.small {
			font-size: var(--text-sm);
			overflow-wrap: anywhere;
		}
		.badge {
			font-size: var(--text-xs);
			padding: 0.05rem 0.5rem;
			border: 1px solid var(--border);
			border-radius: 999px;
		}
		.badge.bad {
			border-color: var(--danger);
			color: var(--danger);
		}
		button.small {
			padding: 0.2rem 0.6rem;
			font-size: var(--text-sm);
		}
		button.danger {
			color: var(--danger);
		}
		.issued {
			border-left: 4px solid var(--accent);
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: end;
		}
		.row.end {
			justify-content: flex-end;
			margin-block-start: 1rem;
		}
		.row input[readonly] {
			flex: 1;
			min-width: min(100%, 18rem);
			font-family: ui-monospace, monospace;
		}
		.names {
			display: grid;
			gap: 0.75rem;
			grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
		}
		.groups {
			display: grid;
			gap: 0.75rem;
			grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
		}
		fieldset {
			border: 1px solid var(--border);
			border-radius: 0.5rem;
			padding: 0.5rem 0.75rem 0.6rem;
			margin: 0;
			display: grid;
			gap: 0.2rem;
		}
		legend {
			font-size: var(--text-sm);
			color: var(--muted);
			padding-inline: 0.25rem;
		}
		.check {
			display: flex;
			gap: 0.5rem;
			align-items: center;
		}
		.edit {
			border-top: 1px solid var(--border);
			padding-block-start: 0.75rem;
		}
		li.disabled strong {
			color: var(--muted);
		}
	}
</style>
