<script lang="ts">
	import { api } from '#lib/api.ts';
	import Hint from '#lib/components/Hint.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { isAdmin } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	const queues = [
		{ key: 'sightings', label: 'Release sightings', href: '/releases/review', ageLabel: 'Oldest received' },
		{ key: 'requests', label: 'Unmatched tracker requests', href: '/releases/requests', ageLabel: 'Oldest received' },
		{ key: 'claims', label: 'Claims with outdated variants', href: '/settings/variants#review-heading', ageLabel: 'Oldest claim opened' }
	] as const;

	const jobResults = {
		running: 'Running',
		succeeded: 'Succeeded',
		failed: 'Failed',
		interrupted: 'Interrupted'
	};

	async function load() {
		const [review, worker, catalog, deliveries, sources, jobs, extensions] = await Promise.allSettled([
			api.reviewQueues(), api.workerStatus(), api.catalogStatus(), api.consumers(),
			api.sources(), api.sourceJobs(), api.extensionStatus()
		]);
		return { review, worker, catalog, deliveries, sources, jobs, extensions };
	}

	let snapshot = $state<Awaited<ReturnType<typeof load>>>();
	let refreshing = $state(true);
	let checkedAt = $state('');

	async function refresh() {
		refreshing = true;
		snapshot = await load();
		checkedAt = new Date().toISOString();
		refreshing = false;
	}

	$effect(() => { void refresh(); });

	const review = $derived(snapshot?.review);
	const worker = $derived(snapshot?.worker);
	const catalog = $derived(snapshot?.catalog);
	const deliveries = $derived(snapshot?.deliveries);
	const sources = $derived(snapshot?.sources);
	const jobs = $derived(snapshot?.jobs);
	const extensions = $derived(snapshot?.extensions);
	const stateLabels = { ok: 'Online', degraded: 'Degraded', down: 'Down' };
</script>

{#snippet timestamp(value: string)}
	<Hint text={dateTime(value)}><time datetime={value}>{ago(value, Date.parse(checkedAt))}</time></Hint>
{/snippet}

<div class="page-heading">
	<h2>Overview</h2>
	<div class="refresh">
		<p class="muted small" role="status">
			{#if refreshing}Checking status…
			{:else if checkedAt}Checked <time datetime={checkedAt}>{dateTime(checkedAt)}</time>
			{/if}
		</p>
		<button class="secondary small" disabled={refreshing} onclick={refresh}>Refresh</button>
	</div>
</div>

<section aria-labelledby="overview-review">
	<h3 id="overview-review">Needs review</h3>
	{#if review?.status === 'fulfilled'}
		<div class="cards">
			{#each queues as queue (queue.key)}
				{@const summary = review.value[queue.key]}
				<div class="card stack">
					<h4><a href={queue.href}>{queue.label}</a></h4>
					<p class="summary">{summary.count} to review</p>
					{#if summary.oldest_at}
						<p class="muted small">{queue.ageLabel} {@render timestamp(summary.oldest_at)}</p>
					{/if}
				</div>
			{/each}
		</div>
	{:else if review?.status === 'rejected'}
		<p class="error">Could not load review queues.</p>
	{/if}
</section>

<section aria-labelledby="overview-health">
	<h3 id="overview-health">System health</h3>
	<div class="cards">
		<div class="card stack">
			<h4><a href="/settings/jobs">Core worker</a></h4>
			{#if worker?.status === 'fulfilled'}
				{@const status = worker.value}
				{@const failed = status.tasks.filter((task) => task.last_run?.error)}
				<p class="summary" class:error={!status.online}>
					{status.online ? 'Online' : status.heartbeat_at ? 'Offline' : 'Awaiting heartbeat'}
				</p>
				{#if status.heartbeat_at}<p class="muted small">Last heartbeat {@render timestamp(status.heartbeat_at)}</p>{/if}
				{#if status.last_pass_at}<p class="muted small">Last pass {@render timestamp(status.last_pass_at)}</p>{/if}
				{#if failed.length}
					<p class="error small">{failed.length} {failed.length === 1 ? 'task' : 'tasks'} failed on the last pass</p>
				{/if}
				{#if isAdmin(session.info?.user?.role)}
					<p class="small"><a href="/settings/logs?component=worker">Worker warnings and errors</a></p>
				{/if}
			{:else if worker?.status === 'rejected'}
				<p class="error">Could not load worker status.</p>
			{/if}
		</div>
		<div class="card stack">
			<h4><a href={isAdmin(session.info?.user?.role)
				? '/settings/releases#catalog-heading'
				: '/settings/jobs#scheduled-heading'}>Catalog sync</a></h4>
			{#if catalog?.status === 'fulfilled'}
				{@const status = catalog.value}
				<p class="summary" class:error={status.configured && !status.running && !status.requested_at && !!status.last_error_at}>
					{!status.configured ? 'Unconfigured' : status.running ? 'Running' : status.requested_at ? 'Queued'
						: status.last_error_at ? 'Failed' : status.last_success_at ? 'Succeeded' : 'Awaiting first sync'}
				</p>
				{#if status.last_success_at}<p class="muted small">Last success {@render timestamp(status.last_success_at)}</p>{/if}
				{#if status.configured && status.last_error_at}
					<p class="error small">Last failure {@render timestamp(status.last_error_at)}</p>
				{/if}
			{:else if catalog?.status === 'rejected'}
				<p class="error">Could not load catalog status.</p>
			{/if}
		</div>
		<div class="card stack">
			<h4><a href="/releases/deliveries">Extension deliveries</a></h4>
			{#if deliveries?.status === 'fulfilled'}
				{@const enabled = deliveries.value.filter((consumer) => consumer.enabled)}
				{@const failed = enabled.reduce((count, consumer) => count + consumer.failed, 0)}
				{@const pending = enabled.reduce((count, consumer) => count + consumer.pending, 0)}
				{#if enabled.length}
					<p class="summary" class:error={failed > 0}>{failed} failed</p>
					<p class="muted small">{pending} waiting</p>
				{:else}
					<p class="muted">No consumers enabled.</p>
				{/if}
			{:else if deliveries?.status === 'rejected'}
				<p class="error">Could not load delivery status.</p>
			{/if}
		</div>
	</div>
</section>

{#if extensions?.status === 'rejected'}
	<section aria-labelledby="overview-extensions">
		<h3 id="overview-extensions">Extensions</h3>
		<p class="error">Could not load extension status.</p>
	</section>
{:else if extensions?.status === 'fulfilled' && extensions.value.length}
	<section aria-labelledby="overview-extensions">
		<h3 id="overview-extensions">Extensions</h3>
		<div class="cards">
			{#each extensions.value as report (`${report.source}:${report.key}`)}
				<div class="card stack">
					<h4>{report.label}</h4>
					<p class="summary" class:error={report.state !== 'ok'}>
						{stateLabels[report.state]}{report.stale ? ' (no recent report)' : ''}
					</p>
					{#if report.detail && !report.stale}<p class="muted small">{report.detail}</p>{/if}
					<p class="muted small">{report.source_label} · last report {@render timestamp(report.reported_at)}</p>
					{#if isAdmin(session.info?.user?.role)}
						<p class="small"><a href={`/settings/logs?component=${encodeURIComponent(report.source)}`}>Warnings and errors</a></p>
					{/if}
				</div>
			{/each}
		</div>
	</section>
{/if}

<section aria-labelledby="overview-sources">
	<h3 id="overview-sources"><a href="/releases/sources">Release sources</a></h3>
	{#if sources?.status === 'fulfilled'}
		{#if sources.value.length}
			<!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users can scroll the table.) -->
			<div class="table-wrap" role="region" aria-labelledby="overview-sources" tabindex="0">
				<table>
					<thead><tr>
						<th scope="col">Source</th>
						<th scope="col">Last batch received</th>
						<th scope="col">Sightings</th>
						<th scope="col"><a href="/settings/jobs">Adapter jobs</a></th>
					</tr></thead>
					<tbody>
						{#each sources.value as source (source.id)}
							{@const sourceJobs = jobs?.status === 'fulfilled' ? jobs.value.filter((job) => job.source_id === source.id) : []}
							<tr>
								<th scope="row">{source.label}</th>
								<td>{#if source.last_batch_at}{@render timestamp(source.last_batch_at)}{:else}No batches yet{/if}</td>
								<td>
									{#if source.unresolved}<a href={`/releases/review?source=${source.id}`}>{source.unresolved} to review</a><br />{/if}
									{#if source.pending}<a href={`/releases/review?source=${source.id}&status=pending`}>{source.pending} waiting for worker</a>{/if}
									{#if !source.unresolved && !source.pending}<span class="muted">None waiting</span>{/if}
								</td>
								<td>
									{#if !source.enabled}<span class="muted">Disabled</span>
									{:else if jobs?.status === 'rejected'}<span class="error">Status unavailable</span>
									{:else if !sourceJobs.length}<span class="muted">No jobs reported</span>
									{:else}
										{#if !sourceJobs[0].online}<p class="error">Adapter offline</p>{/if}
										<ul class="job-results">
											{#each sourceJobs as job (job.job)}
											{@const runAt = job.result === 'running' ? job.started_at : job.finished_at}
												<li>
													{job.label} · <span class:error={job.result === 'failed' || job.result === 'interrupted'}>{job.result ? jobResults[job.result] : 'Awaiting first run'}</span>
													{#if runAt}{@render timestamp(runAt)}{/if}
												</li>
											{/each}
										</ul>
									{/if}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{:else}
			<p class="muted">No release sources configured.</p>
		{/if}
	{:else if sources?.status === 'rejected'}
		<p class="error">Could not load release sources.</p>
	{/if}
</section>

<style>
	@layer components {
		section { display: grid; gap: 0.75rem; min-width: 0; }
		.page-heading, .refresh { display: flex; align-items: center; flex-wrap: wrap; gap: 0.75rem; }
		.page-heading { justify-content: space-between; }
		.page-heading h2, section h3, .cards :is(h4, p), .refresh p { margin: 0; }
		.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: 0.75rem; }
		.cards .card { align-content: start; gap: 0.35rem; }
		.summary { font-size: 1.15em; font-weight: 700; }
		.table-wrap { overflow-x: auto; }
		td, th { text-align: left; vertical-align: top; }
		@media (width < 48rem) {
			.page-heading { display: grid; gap: var(--space-1); }
			.refresh {
				display: grid;
				grid-template-columns: minmax(0, 1fr) auto;
			}
			.refresh button { min-block-size: 2.75rem; }
		}
		.job-results { padding: 0; margin: 0; list-style: none; }
	}
</style>
