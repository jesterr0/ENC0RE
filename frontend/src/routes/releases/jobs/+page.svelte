<script lang="ts">
	import { api, type SourceJob, type CatalogStatus } from '#lib/api.ts';
	import { dateTime } from '#lib/format.ts';
	import ReleasesNav from '#lib/ReleasesNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	let jobs = $state<SourceJob[]>([]);
	let catalog = $state<CatalogStatus>();
	let error = $state('');
	let busy = $state(false);

	async function refresh() {
		try {
			[jobs, catalog] = await Promise.all([api.sourceJobs(), api.catalogStatus()]);
			error = '';
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		if (session.info?.user?.role !== 'manager') return;
		void refresh();
		const timer = setInterval(refresh, 15000);
		return () => clearInterval(timer);
	});

	async function run(job?: SourceJob) {
		busy = true;
		try {
			if (job) await api.queueSourceJob(job.source_id, job.job);
			else await api.requestCatalogRefresh();
			await refresh();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	const time = (value: string | null | undefined) => value ? dateTime(value) : '—';
	const duration = (value: number | null | undefined) => value == null ? '—' : `${value.toFixed(1)} s`;
</script>

<main>
	<h1>Releases</h1>
	<ReleasesNav />
	{#if session.info?.user?.role === 'manager'}
		<h2>Jobs</h2>
		{#if error}<p role="alert">{error}</p>{/if}
		<div class="table-wrap">
			<table>
				<thead><tr><th>Job</th><th>Status</th><th>Last start</th><th>Last finish</th><th>Duration</th><th>Next run</th><th>Last error</th><th>Action</th></tr></thead>
				<tbody>
					{#if catalog}
						<tr>
							<th scope="row">TMDB catalog</th>
							<td>{!catalog.configured ? 'Disabled' : catalog.requested_at ? 'Queued' : catalog.last_error ? 'Failed' : catalog.last_success_at ? 'Succeeded' : 'Awaiting first run'}</td>
							<td>{time(catalog.last_started_at)}</td>
							<td>{time(catalog.last_error_at ?? catalog.last_success_at)}</td>
							<td>{duration(catalog.duration_seconds)}</td><td>{time(catalog.next_at)}</td>
							<td>{catalog.last_error ?? '—'}</td>
							<td><button disabled={busy || !catalog.configured || !!catalog.requested_at} onclick={() => run()}>Run now</button></td>
						</tr>
					{/if}
					{#each jobs as job (`${job.source_id}/${job.job}`)}
						<tr>
							<th scope="row">{job.source} · {job.label}</th>
							<td>{!job.enabled ? 'Disabled' : !job.online ? 'Offline' : job.result === 'running' ? 'Running' : job.queued ? 'Queued' : job.result ?? 'Awaiting first run'}</td>
							<td>{time(job.started_at)}</td><td>{time(job.finished_at)}</td>
							<td>{duration(job.duration)}</td><td>{time(job.online ? job.next_at : null)}</td><td>{job.error ?? '—'}</td>
							<td><button disabled={busy || !job.enabled || !job.online || !!job.queued || job.result === 'running'} onclick={() => run(job)}>Run now</button></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		{#if jobs.length === 0}<p>Tracker jobs appear when their adapters connect.</p>{/if}
	{/if}
</main>

<style>
	.table-wrap { overflow-x: auto; }
	th, td { padding: 0.5rem; text-align: start; }
</style>
