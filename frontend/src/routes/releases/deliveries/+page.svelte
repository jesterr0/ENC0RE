<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Completion consumers and their deliveries: what reached them and what failed.
	import { api, type ConsumerInfo, type Delivery } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	let consumers = $state<ConsumerInfo[]>([]);
	let failed = $state<Delivery[]>([]);
	let waiting = $state<Delivery[]>([]);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);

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
		reload();
	});

	async function retry(d: Delivery) {
		error = null;
		notice = null;
		try {
			await api.retryDelivery(d.id);
			notice = `Retrying delivery to ${d.consumer}. The worker sends it shortly.`;
			await reload();
		} catch (e) {
			error = (e as Error).message;
		}
	}
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />

	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if notice}<p class="ok" role="status">{notice}</p>{/if}

		<section aria-labelledby="consumers-heading" class="stack">
			<h2 id="consumers-heading">Consumers</h2>
			<p class="muted">
				Extensions that act on completed claims. The operator enables them by ID with
				<code>ENC0RE_EXTENSIONS</code>; a failed delivery never reopens a claim.
			</p>
			{#if consumers.length === 0}
				<p class="muted">No consumers are enabled.</p>
			{:else}
				<ul class="list">
					{#each consumers as c (c.name)}
						<li class="card">
							<div class="head">
								<strong>{c.name}</strong>
								{#if !c.enabled}<span class="badge">not enabled</span>
								{:else if c.last_error_at && (!c.last_success_at || new Date(c.last_error_at) > new Date(c.last_success_at))}
									<span class="badge bad">failing</span>
								{:else}<span class="badge">ok</span>{/if}
							</div>
							<p class="muted small">
								Last success <Hint text={dateTime(c.last_success_at)}>{ago(c.last_success_at)}</Hint>
								· {c.delivered} delivered · {c.pending} waiting · {c.failed} failed
							</p>
							{#if c.last_error}
								<p class="error small">Last error ({ago(c.last_error_at)}): {c.last_error}</p>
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
										<strong>{d.title ?? 'Claim'}</strong>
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
			margin-block-start: 0.25rem;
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
	}
</style>
