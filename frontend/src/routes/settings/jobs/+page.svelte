<script lang="ts">
	import { api, type CatalogStatus, type SourceJob, type WorkerStatus } from '#lib/api.ts';
	import { dateTime } from '#lib/format.ts';
	import { isAdmin } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	const admin = $derived(isAdmin(session.info?.user?.role));
	let catalog = $state<CatalogStatus>();
	let jobs = $state<SourceJob[]>();
	let worker = $state<WorkerStatus>();
	let loadErrors = $state<string[]>([]);
	let actionError = $state('');
	let notice = $state('');
	let busy = $state('');
	let pendingRefresh: Promise<void> | undefined;

	function refresh() {
		return pendingRefresh ??= load().finally(() => { pendingRefresh = undefined; });
	}

	async function load() {
		const [catalogResult, jobsResult, workerResult] = await Promise.allSettled([
			api.catalogStatus(),
			api.sourceJobs(),
			api.workerStatus()
		]);
		const errors = [];
		if (catalogResult.status === 'fulfilled') catalog = catalogResult.value;
		else errors.push('Could not load catalog status.');
		if (jobsResult.status === 'fulfilled') jobs = jobsResult.value;
		else errors.push('Could not load tracker jobs.');
		if (workerResult.status === 'fulfilled') worker = workerResult.value;
		else errors.push('Could not load core worker status.');
		loadErrors = errors;
	}

	$effect(() => {
		void refresh();
		const timer = setInterval(refresh, 15000);
		return () => clearInterval(timer);
	});

	type ScheduledJob = {
		key: string;
		label: string;
		status: string;
		startedAt?: string | null;
		finishedAt?: string | null;
		nextAt?: string | null;
		duration?: number | null;
		error?: string | null;
		canRun: boolean;
		requestRun: () => Promise<unknown>;
	};

	const time = (value: string | null | undefined) => value ? dateTime(value) : '—';

	function catalogJob(status: CatalogStatus): ScheduledJob {
		const finishedAt = status.last_error_at ?? status.last_success_at;
		const failedDuration = status.last_error_at && status.last_started_at
			? (Date.parse(status.last_error_at) - Date.parse(status.last_started_at)) / 1000
			: null;
		return {
			key: 'catalog',
			label: 'TMDB catalog',
			status: !status.configured ? 'Disabled'
				: status.running ? 'Running'
				: status.requested_at ? 'Queued'
				: status.last_error ? 'Failed'
				: status.last_success_at ? 'Succeeded' : 'Awaiting first run',
			startedAt: status.last_started_at,
			finishedAt,
			nextAt: status.running || status.requested_at ? null : status.next_at,
			duration: status.last_error_at
				? (failedDuration != null && failedDuration >= 0 ? failedDuration : null)
				: status.duration_seconds,
			error: status.last_error,
			canRun: status.configured && !status.running && !status.requested_at,
			requestRun: api.requestCatalogRefresh
		};
	}

	const trackerStatus = {
		running: 'Running',
		succeeded: 'Succeeded',
		failed: 'Failed',
		interrupted: 'Interrupted'
	};

	function trackerJob(job: SourceJob): ScheduledJob {
		return {
			key: `${job.source_id}/${job.job}`,
			label: `${job.source} · ${job.label}`,
			status: !job.enabled ? 'Disabled'
				: !job.online ? 'Offline'
				: job.result === 'running' ? 'Running'
				: job.queued ? 'Queued'
				: job.result ? trackerStatus[job.result] : 'Awaiting first run',
			startedAt: job.started_at,
			finishedAt: job.finished_at,
			nextAt: job.enabled && job.online ? job.next_at : null,
			duration: job.duration,
			error: job.error,
			canRun: job.enabled && job.online && !job.queued && job.result !== 'running',
			requestRun: () => api.queueSourceJob(job.source_id, job.job)
		};
	}

	const scheduled = $derived([
		...(catalog ? [catalogJob(catalog)] : []),
		...(jobs ?? []).map(trackerJob)
	]);

	async function run(key: string, label: string, requestRun: () => Promise<unknown>) {
		busy = key;
		actionError = '';
		notice = '';
		try {
			await requestRun();
			notice = `Run requested for ${label}.`;
			await pendingRefresh;
			await refresh();
		} catch (error) {
			actionError = (error as Error).message;
		} finally {
			busy = '';
		}
	}
</script>

<h2>Jobs</h2>
{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
{#if notice}<p role="status">{notice}</p>{/if}
{#each loadErrors as error (error)}
	<p class="error" role="alert">{error}</p>
{/each}

<section aria-labelledby="scheduled-heading">
	<h3 id="scheduled-heading">Scheduled jobs</h3>
	{#if scheduled.length}
		<!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users can scroll the table.) -->
		<div class="table-wrap" role="region" aria-labelledby="scheduled-heading" tabindex="0">
			<table>
				<thead>
					<tr>
						<th scope="col">Job</th>
						<th scope="col">Status</th>
						<th scope="col">Last start</th>
						<th scope="col">Last finish</th>
						<th scope="col">Duration</th>
						<th scope="col">Next run</th>
						<th scope="col">Last error</th>
						{#if admin}<th scope="col">Action</th>{/if}
					</tr>
				</thead>
				<tbody>
					{#each scheduled as job (job.key)}
						<tr>
							<th scope="row">{job.label}</th>
							<td>{job.status}</td>
							<td>{time(job.startedAt)}</td>
							<td>{time(job.finishedAt)}</td>
							<td>{job.duration == null ? '—' : `${job.duration.toFixed(1)} s`}</td>
							<td>{time(job.nextAt)}</td>
							<td class="error-detail">{job.error ?? '—'}</td>
							{#if admin}<td>
								<button
									class="secondary small"
									disabled={!!busy || !job.canRun}
									aria-label={`Run now: ${job.label}`}
									onclick={() => run(job.key, job.label, job.requestRun)}
								>{busy === job.key ? 'Requesting…' : 'Run now'}</button>
							</td>{/if}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
	{#if jobs?.length === 0}<p>Tracker jobs appear when their adapters report them.</p>{/if}
</section>

<section aria-labelledby="worker-heading">
	<h3 id="worker-heading">Core worker tasks</h3>
	{#if worker}
		<p>
			<strong>Worker {worker.online ? 'online' : worker.heartbeat_at ? 'offline' : 'has not reported'}</strong>
			{#if worker.heartbeat_at} · Last heartbeat {time(worker.heartbeat_at)}{/if}
			{#if worker.last_pass_at} · Last core pass {time(worker.last_pass_at)}{/if}
		</p>
		<!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users can scroll the table.) -->
		<div class="table-wrap" role="region" aria-labelledby="worker-heading" tabindex="0">
			<table>
				<thead>
					<tr>
						<th scope="col">Task</th>
						<th scope="col">Status</th>
						<th scope="col">Last finish</th>
						<th scope="col">Error</th>
						{#if admin}<th scope="col">Action</th>{/if}
					</tr>
				</thead>
				<tbody>
					{#each worker.tasks as task (task.key)}
						{@const key = `core/${task.key}`}
						<tr>
							<th scope="row">{task.label}</th>
							<td>{task.requested_at ? 'Queued' : !task.last_run ? 'Awaiting first run' : task.last_run.error ? 'Failed' : 'Succeeded'}</td>
							<td>{time(task.last_run?.finished_at)}</td>
							<td class="error-detail">{task.last_run?.error ?? '—'}</td>
							{#if admin}<td>
								<button
									class="secondary small"
									disabled={!!busy || !worker.online || !!task.requested_at}
									aria-label={`Run now: ${task.label}`}
									onclick={() => run(key, task.label, () => api.requestCoreTask(task.key))}
								>{busy === key ? 'Requesting…' : 'Run now'}</button>
							</td>{/if}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</section>

<style>
	@layer components {
		section { display: grid; gap: 0.75rem; min-width: 0; }
		.table-wrap { overflow-x: auto; }
		table { width: 100%; }
		th, td { padding: 0.5rem; text-align: start; vertical-align: top; }
		button { white-space: nowrap; }
		.error-detail { overflow-wrap: anywhere; }
	}
</style>
