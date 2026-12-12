<script lang="ts">
	import { timestampDate } from '#lib/format.ts';
	// One member's contribution: totals and status, entries with the date each
	// falls off, pending claims. Managers also get adjust / set value / recompute.
	import { api, type ContributionCategory, type ContributionEntry, type ContributionMember } from './api.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import StatusBadge from './ContributionStatus.svelte';

	let {
		data = $bindable(),
		manage = false,
		onshowall,
		onchanged
	}: {
		data: ContributionMember;
		manage?: boolean;
		onshowall?: (all: boolean) => void;
		// Called after a manager changed this member's points.
		onchanged?: () => void;
	} = $props();

	const feedback = new Feedback();
	let showAll = $state(false);
	let adjustPoints = $state<number | null>(null);
	let adjustReason = $state('');
	let adjustCategory = $state<ContributionCategory | ''>('');
	const categoryLabels: Record<ContributionCategory, string> = {
		bonus: 'Bonus',
		correction: 'Correction',
		carry_over: 'Carry-over',
		other: 'Other'
	};
	// Empty: earned now. A day older than the window counts toward all-time only.
	let adjustEarnedOn = $state('');
	const today = new Date().toISOString().slice(0, 10);
	// Entry being given a value by a manager.
	let valuing = $state<ContributionEntry | null>(null);
	let valuePoints = $state<number | null>(null);
	let valueReason = $state('');

	const date = (v: string | null) => (v ? timestampDate(v) : '—');
	const pts = (v: number | null) => (v === null ? 'needs value' : v.toLocaleString());
	const scope = (c: ContributionEntry['claim']) =>
		!c ? '' : c.media_type === 'movie' ? 'Movie' : c.season_number === 0 ? 'Specials' : `Season ${c.season_number}`;

	function toggleAll(on: boolean) {
		showAll = on;
		onshowall?.(on);
	}

	function adjust(event: SubmitEvent) {
		event.preventDefault();
		if (!adjustPoints) return;
		feedback.run(async () => {
			data = await api.adjustContribution(
				data.summary.member_id,
				adjustPoints!,
				adjustReason.trim(),
				adjustEarnedOn || null,
				adjustCategory || null
			);
			adjustPoints = null;
			adjustReason = '';
			adjustCategory = '';
			adjustEarnedOn = '';
			onchanged?.();
		}, 'Adjustment added.');
	}

	function setValue(event: SubmitEvent) {
		event.preventDefault();
		if (valuing === null || valuePoints === null) return;
		feedback.run(async () => {
			data = await api.setEntryPoints(valuing!.id, valuePoints!, valueReason.trim());
			valuing = null;
			valuePoints = null;
			valueReason = '';
			onchanged?.();
		}, 'Points set.');
	}

	function recompute() {
		let text = '';
		feedback.run(async () => {
			const { changed } = await api.recomputeContribution(data.summary.member_id);
			data = await api.memberContribution(data.summary.member_id, showAll);
			text = `${changed} entr${changed === 1 ? 'y' : 'ies'} revalued under the current rules.`;
			if (changed) onchanged?.();
		}).then((ok) => ok && feedback.show('ok', text));
	}
</script>

<div class="stack" {@attach feedback.track}>
	<dl class="totals">
		<div>
			<dt>Active points</dt>
			<dd>{data.summary.active_points.toLocaleString()}{#if data.minimum !== null}<span class="muted">{` / ${data.minimum}`}</span>{/if}</dd>
		</div>
		<div>
			<dt>All time</dt>
			<dd>{data.summary.all_time_points.toLocaleString()}</dd>
		</div>
		<div>
			<dt>Status</dt>
			<dd><StatusBadge status={data.summary.status} />{#if data.summary.exempt}{' '}<span class="muted">Exempt</span>{/if}</dd>
		</div>
		<div>
			<dt>Falling off in {data.warning_days} days</dt>
			<dd>{data.summary.falling_points.toLocaleString()}</dd>
		</div>
	</dl>
	<p class="muted">Points count for {data.window_days} days after they are earned, then fall off.</p>

	<section aria-label="Entries">
		<div class="row">
			<h3>{showAll ? 'Every entry' : 'Active entries'}</h3>
			<label class="inline"><input type="checkbox" checked={showAll}
				onchange={(e) => toggleAll(e.currentTarget.checked)} /> Show fallen-off entries</label>
		</div>
		{#if data.entries.length === 0}
			<p class="muted">Nothing yet.</p>
		{:else}
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-label="Entries">
				<table>
					<thead>
						<tr><th scope="col">Earned</th><th scope="col">For</th><th scope="col">Points</th><th scope="col">Falls off</th></tr>
					</thead>
					<tbody>
						{#each data.entries as e (e.id)}
							<tr class:inactive={!e.active}>
								<td>{date(e.earned_at)}</td>
								<td>
									{#if e.claim}
										<a href={`/title/${e.claim.media_type}/${e.claim.tmdb_id}`}>{e.claim.title}</a>
										<span class="muted">· {scope(e.claim)} · {e.claim.variant_label}</span>
									{:else}
										{e.category ? categoryLabels[e.category] : 'Adjustment'}
									{/if}
									{#if e.reason}<span class="muted">· “{e.reason}”{e.actor ? ` by ${e.actor}` : ''}</span>{/if}
								</td>
								<td>
									<span class:needs={e.points === null}>{pts(e.points)}</span>
									{#if e.episodes}<span class="muted">({e.episodes} ep)</span>{/if}
									{#if manage && e.kind === 'claim'}
										<button type="button" class="secondary small" onclick={() => {
											valuing = e;
											valuePoints = e.points;
										}}>Set</button>
									{/if}
								</td>
								<td>{e.active ? date(e.falls_off_at) : 'fallen off'}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>

	{#if manage && valuing !== null}
		<p class="muted">Setting the points for {valuing.claim
			? `${valuing.claim.title} · ${scope(valuing.claim)} · ${valuing.claim.variant_label}`
			: 'this entry'}, earned {date(valuing.earned_at)}.</p>
		<form class="row" onsubmit={setValue} aria-label="Set an entry's points">
			<div class="field">
				<label for="value-points">Points</label>
				<input id="value-points" type="number" min="0" max="100000" step="0.25" required bind:value={valuePoints} />
			</div>
			<div class="field grow">
				<label for="value-reason">Reason</label>
				<input id="value-reason" required maxlength="500" bind:value={valueReason} placeholder="e.g. 8 episodes" />
			</div>
			<button type="submit">Save</button>
			<button type="button" class="secondary" onclick={() => (valuing = null)}>Cancel</button>
		</form>
	{/if}

	{#if data.pending.length}
		<section aria-label="Pending">
			<h3>Pending</h3>
			<p class="muted">What active claims would earn under the current rules. Not counted yet.</p>
			<ul>
				{#each data.pending as p (p.claim.id)}
					<li>
						<a href={`/title/${p.claim.media_type}/${p.claim.tmdb_id}`}>{p.claim.title}</a>
						<span class="muted">· {scope(p.claim)} · {p.claim.variant_label}</span>:
						{pts(p.points)}{#if p.episodes} <span class="muted">({p.episodes} ep)</span>{/if}
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	{#if manage}
		<form class="row" onsubmit={adjust} aria-label="Add an adjustment">
			<div class="field">
				<label for="adjust-points">Adjust by</label>
				<input id="adjust-points" type="number" min="-100000" max="100000" step="0.25" required bind:value={adjustPoints} />
			</div>
			<div class="field">
				<label for="adjust-category">Type <span class="muted">(optional)</span></label>
				<select id="adjust-category" bind:value={adjustCategory}>
					<option value="">Adjustment</option>
					{#each Object.entries(categoryLabels) as [value, label] (value)}
						<option {value}>{label}</option>
					{/each}
				</select>
			</div>
			<div class="field grow">
				<label for="adjust-reason">Reason</label>
				<input id="adjust-reason" required maxlength="500" bind:value={adjustReason} />
			</div>
			<div class="field">
				<label for="adjust-earned">Earned on <span class="muted">(optional)</span></label>
				<input id="adjust-earned" type="date" max={today} bind:value={adjustEarnedOn} />
			</div>
			<button type="submit" disabled={!adjustPoints}>Add adjustment</button>
			<button type="button" class="secondary" onclick={recompute}>Revalue under current rules</button>
		</form>
	{/if}
	<FeedbackLine {feedback} />
</div>

<style>
	@layer components {
		.totals {
			display: flex;
			flex-wrap: wrap;
			gap: 1.5rem;
			margin: 0;
		}
		.totals dt {
			color: var(--muted);
			font-size: var(--text-sm);
		}
		.totals dd {
			margin: 0;
			font-size: var(--text-lg);
			font-weight: 600;
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: end;
			justify-content: space-between;
		}
		form.row {
			justify-content: start;
		}
		.grow {
			flex: 1;
			min-width: 12rem;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		tr.inactive {
			opacity: 0.6;
		}
		.needs {
			color: var(--danger);
			font-weight: 600;
		}
		button.small {
			padding: 0.1rem 0.5rem;
			font-size: var(--text-sm);
			margin-inline-start: 0.4rem;
		}
	}
</style>
