<script lang="ts">
	import { timestampDate } from '#lib/format.ts';
	import { isStaff } from '#lib/permissions.ts';
	// The member's own contribution; managers also get every member's standing.
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { tick } from 'svelte';
	import {
		api,
		type ContributionMember,
		type ContributionStatus,
		type ContributionSummary
	} from '#lib/api.ts';
	import ContributionDetail from '#lib/ContributionDetail.svelte';
	import StatusBadge from '#lib/ContributionStatus.svelte';
	import MemberName from '#lib/MemberName.svelte';
	import LabelChip from '#lib/LabelChip.svelte';
	import { labelsFor } from '#lib/labels.svelte.ts';
	import Select from '#lib/components/Select.svelte';
	import { session } from '#lib/session.svelte.ts';

	const manager = $derived(isStaff(session.info?.user?.role));
	let mine = $state<ContributionMember | null>(null);
	let members = $state<ContributionSummary[]>([]);
	let selected = $state<ContributionMember | null>(null);
	let error = $state<string | null>(null);
	let detail = $state<HTMLElement | null>(null);
	// Bumped after a manager changes someone's points, so the lists reload.
	let version = $state(0);

	const statusFilter = $derived((page.url.searchParams.get('status') ?? '') as ContributionStatus | '');
	const memberId = $derived(Number(page.url.searchParams.get('member')) || null);

	$effect(() => {
		void version;
		api.myContribution().then((m) => (mine = m), (e) => (error = (e as Error).message));
	});
	$effect(() => {
		if (!manager) return;
		void version;
		api.contributionMembers(statusFilter || undefined).then(
			(m) => (members = m),
			(e) => (error = (e as Error).message)
		);
	});
	$effect(() => {
		if (!manager || memberId === null) {
			selected = null;
			return;
		}
		api.memberContribution(memberId).then(
			async (m) => {
				const opening = selected?.summary.member_id !== m.summary.member_id;
				selected = m;
				if (!opening) return;
				await tick();
				detail?.scrollIntoView({ block: 'start', behavior: 'smooth' });
			},
			(e) => (error = (e as Error).message)
		);
	});

	function setParam(name: string, value: string | null) {
		const next = new URLSearchParams(page.url.searchParams.toString());
		if (value) next.set(name, value);
		else next.delete(name);
		goto(`?${next}`, { reset: false });
	}

	const date = (v: string | null) => (v ? timestampDate(v) : '—');
</script>

<main class="stack">
	<h1>Contribution</h1>
	{#if error}<p class="error" role="alert">{error}</p>{/if}

	<section class="card stack" aria-labelledby="mine-heading">
		<h2 id="mine-heading">Yours</h2>
		{#if mine}
			<ContributionDetail bind:data={mine}
				onshowall={async (all) => (mine = await api.myContribution(all))} />
		{:else if !error}
			<p class="muted">Loading…</p>
		{/if}
	</section>

	{#if manager}
		<section class="card stack" aria-labelledby="members-heading">
			<div class="head">
				<h2 id="members-heading">Members</h2>
				<div class="field">
					<label for="status-filter">Status</label>
					<Select id="status-filter" value={statusFilter} onchange={(v) => setParam('status', v)} options={[
						{ value: '', label: 'Any' },
						{ value: 'below', label: 'Below minimum' },
						{ value: 'at_risk', label: 'At risk' },
						{ value: 'new', label: 'New' },
						{ value: 'on_track', label: 'On track' }
					]} />
				</div>
			</div>
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="members-heading">
				<table>
					<thead>
						<tr>
							<th scope="col">Member</th>
							<th scope="col">Status</th>
							<th scope="col">Active</th>
							<th scope="col">All time</th>
							<th scope="col">Minimum</th>
							<th scope="col">Last completion</th>
						</tr>
					</thead>
					<tbody>
						{#each members as m (m.member_id)}
							<tr aria-current={m.member_id === memberId ? 'true' : undefined}>
								<td>
									<a href={`?member=${m.member_id}${statusFilter ? `&status=${statusFilter}` : ''}`}
										data-sveltekit-noscroll>
										<MemberName name={m.username} /></a>
									{#if m.needs_value}<span class="needs">· {m.needs_value} need a value</span>{/if}
								</td>
								<td><StatusBadge status={m.status} /></td>
								<td>{m.active_points.toLocaleString()}</td>
								<td>{m.all_time_points.toLocaleString()}</td>
								<td>{m.exempt ? 'Exempt' : (m.minimum?.toLocaleString() ?? '—')}</td>
								<td>{date(m.last_completion)}</td>
							</tr>
						{:else}
							<tr><td colspan="6" class="muted">No members{statusFilter ? ' with that status' : ''}.</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		</section>

		{#if selected}
			<section class="card stack detail" aria-labelledby="member-heading" bind:this={detail}>
				<div class="head">
					<div class="who">
						<h2 id="member-heading">{selected.summary.username}</h2>
						{#each labelsFor(selected.summary.username) as label (label.id)}<LabelChip {label} />{/each}
					</div>
					<button type="button" class="secondary" onclick={() => setParam('member', null)}>Close</button>
				</div>
				{#key selected.summary.member_id}
					<ContributionDetail bind:data={selected} manage
						onshowall={async (all) => (selected = await api.memberContribution(memberId!, all))}
						onchanged={() => version++} />
				{/key}
			</section>
		{/if}
	{/if}
</main>

<style>
	@layer components {
		main {
			--page-width: 60rem;
			gap: 1.5rem;
		}
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		.who {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
		}
		.head {
			display: flex;
			flex-wrap: wrap;
			gap: 1rem;
			align-items: end;
			justify-content: space-between;
		}
		.detail {
			scroll-margin-top: 5rem;
		}
		tr[aria-current] {
			background: var(--surface-raised, transparent);
		}
		.needs {
			color: var(--danger);
			font-size: var(--text-sm);
		}
	}
</style>
