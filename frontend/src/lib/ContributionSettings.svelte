<script lang="ts">
	// Settings → Contribution (decision 0004): the switch, the window, the
	// minimum and the point rules. Reachable while the module is off.
	import { api, type ContributionRule, type ContributionSettings, type PointsReportSchedule } from './api.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import { isAdmin } from './permissions.ts';
	import { loadSession, session } from './session.svelte.ts';

	const feedback = new Feedback();
	let current = $state<ContributionSettings | null>(null);
	let enabled = $state(false);
	let windowDays = $state<number | null | undefined>(42);
	let warningDays = $state<number | null | undefined>(14);
	let graceDays = $state<number | null | undefined>(42);
	let minimum = $state<number | null | undefined>(null);
	let roundUp = $state(false);
	let backfillPast = $state(true);
	// Each rule's match as editable text: "res=2160p, cut=directors".
	let rules = $state<(Omit<ContributionRule, 'match'> & { match: string })[]>([]);

	function load(s: ContributionSettings) {
		current = s;
		enabled = s.enabled;
		windowDays = s.window_days;
		warningDays = s.warning_days;
		graceDays = s.grace_days;
		minimum = s.minimum;
		roundUp = s.round_up_seasons;
		rules = s.rules.map((r) => ({
			...r,
			match: Object.entries(r.match)
				.map(([k, v]) => `${k}=${v}`)
				.join(', ')
		}));
	}

	$effect(() => {
		api.contributionSettings().then(load, (e) => feedback.show('error', (e as Error).message));
	});

	// The weekly report to staff (operator event ops.points_report); admins set it.
	const reportFeedback = new Feedback();
	const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
	let report = $state<PointsReportSchedule | null>(null);

	$effect(() => {
		if (isAdmin(session.info?.user?.role)) {
			api.pointsReport().then((r) => (report = r), (e) => reportFeedback.show('error', (e as Error).message));
		}
	});

	function saveReport(event: SubmitEvent) {
		event.preventDefault();
		if (!report) return;
		const body = report;
		reportFeedback
			.run(async () => (report = await api.updatePointsReport(body)))
			.then((ok) => ok && reportFeedback.show('ok', 'Weekly report saved.'));
	}

	function parseMatch(text: string): Record<string, string> {
		const out: Record<string, string> = {};
		for (const part of text.split(',')) {
			const [k, v] = part.split('=').map((x) => x?.trim().toLowerCase());
			if (k && v) out[k] = v;
		}
		return out;
	}

	const num = (v: number | null | undefined) => (typeof v === 'number' && !Number.isNaN(v) ? v : null);

	function save(event: SubmitEvent) {
		event.preventDefault();
		const turningOn = enabled && !current?.enabled;
		let text = 'Contribution settings saved.';
		feedback
			.run(async () => {
				const saved = await api.updateContributionSettings({
					enabled,
					window_days: num(windowDays) ?? 42,
					warning_days: num(warningDays) ?? 14,
					grace_days: num(graceDays) ?? 42,
					minimum: num(minimum),
					round_up_seasons: roundUp,
					rules: rules.map((r, i) => ({
						label: r.label,
						match: i === rules.length - 1 ? {} : parseMatch(r.match),
						movie: num(r.movie),
						episode: num(r.episode)
					})),
					backfill: enabled && backfillPast && (current?.unbackfilled ?? 0) > 0
				});
				load(saved);
				if (saved.backfilled) text += ` ${saved.backfilled} past completions were given points.`;
				if (turningOn || (!enabled && current)) await loadSession();
			})
			.then((ok) => ok && feedback.show('ok', text));
	}

	function addRule() {
		// New rules go before the default, which stays last.
		rules.splice(rules.length - 1, 0, { label: '', match: '', movie: null, episode: null });
	}
</script>

<form class="card stack" onsubmit={save} aria-labelledby="contribution-heading" {@attach feedback.track}>
	<h2 id="contribution-heading">Contribution</h2>
	<p class="muted">
		Points for completed claims, so members and managers can see who releases regularly. Points count
		for a set number of days, then fall off; an all-time total is kept too. Off: the Contribution page is
		hidden and the points are kept.
	</p>
	{#if current}
		<label class="inline"><input type="checkbox" bind:checked={enabled} /> Track contribution</label>
		{#if enabled && current.unbackfilled > 0}
			<label class="inline">
				<input type="checkbox" bind:checked={backfillPast} />
				Give points for the {current.unbackfilled} completed claim{current.unbackfilled === 1 ? '' : 's'}
				that have none yet
			</label>
		{/if}
		<div class="row top">
			<div class="field">
				<label for="c-window">Points count for (days)</label>
				<input id="c-window" type="number" min="1" max="3650" required bind:value={windowDays} />
			</div>
			<div class="field">
				<label for="c-minimum">Minimum active points</label>
				<input id="c-minimum" type="number" min="0" max="100000" step="0.5" bind:value={minimum}
					placeholder="None" aria-describedby="c-minimum-hint" />
				<small id="c-minimum-hint" class="muted">Empty: no minimum, everyone is on track.</small>
			</div>
			<div class="field">
				<label for="c-warning">Warn this many days ahead</label>
				<input id="c-warning" type="number" min="0" max="3650" required bind:value={warningDays} />
			</div>
			<div class="field">
				<label for="c-grace">New members' grace (days)</label>
				<input id="c-grace" type="number" min="0" max="3650" required bind:value={graceDays} />
			</div>
		</div>
		<label class="inline"><input type="checkbox" bind:checked={roundUp} /> Round a season up to a whole point</label>

		<fieldset class="stack">
			<legend>Point rules</legend>
			<p class="muted">
				The first rule that matches a claim's variant gives its points: per movie, or per episode of a season
				(episode counts come from the catalog; a season without one waits for a manager to set its points).
				Match on variant values such as <code>res=2160p</code> or <code>cut=directors</code>. Leave a value
				empty to let the next rule decide. Changes apply to new points; revalue a member on purpose from the
				Contribution page.
			</p>
			{#each rules as rule, i (i)}
				{@const isDefault = i === rules.length - 1}
				<div class="rule">
					<div class="field">
						<label for={`rule-label-${i}`}>{isDefault ? 'Default rule' : `Rule ${i + 1}`}</label>
						<input id={`rule-label-${i}`} bind:value={rule.label} required maxlength="60" />
					</div>
					<div class="field grow">
						<label for={`rule-match-${i}`}>Matches</label>
						{#if isDefault}
							<input id={`rule-match-${i}`} value="Everything else" disabled />
						{:else}
							<input id={`rule-match-${i}`} bind:value={rule.match} placeholder="res=2160p" class="mono" />
						{/if}
					</div>
					<div class="field">
						<label for={`rule-movie-${i}`}>Per movie</label>
						<input id={`rule-movie-${i}`} type="number" min="0" max="1000" step="0.25"
							bind:value={rule.movie} required={isDefault} />
					</div>
					<div class="field">
						<label for={`rule-episode-${i}`}>Per episode</label>
						<input id={`rule-episode-${i}`} type="number" min="0" max="1000" step="0.05"
							bind:value={rule.episode} required={isDefault} />
					</div>
					{#if !isDefault}
						<button type="button" class="secondary small" onclick={() => rules.splice(i, 1)}>Remove</button>
					{/if}
				</div>
			{/each}
			<div><button type="button" class="secondary small" onclick={addRule}
				disabled={rules.length >= 32}>Add rule</button></div>
		</fieldset>
		<div><button type="submit">Save</button></div>
	{/if}
	<FeedbackLine {feedback} />
</form>

{#if report}
	<form class="card stack" onsubmit={saveReport} aria-labelledby="points-report-heading" {@attach reportFeedback.track}>
		<h2 id="points-report-heading">Weekly points report</h2>
		<p class="muted">
			Sends every member's points and standing to staff once a week, through an extension that listens for it
			(a staff chat room, for example). Nothing is sent without such an extension, or while Contribution is off.
		</p>
		<label class="inline"><input type="checkbox" bind:checked={report.enabled} /> Send the weekly report</label>
		{#if report.enabled}
			<div class="row top">
				<div class="field">
					<label for="r-day">Day</label>
					<select id="r-day" bind:value={report.weekday}>
						{#each weekdays as day, i (i)}<option value={i}>{day}</option>{/each}
					</select>
				</div>
				<div class="field">
					<label for="r-hour">Hour (UTC)</label>
					<input id="r-hour" type="number" min="0" max="23" required bind:value={report.hour} />
				</div>
			</div>
		{/if}
		<div><button type="submit">Save</button></div>
		<FeedbackLine feedback={reportFeedback} />
	</form>
{/if}

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		fieldset {
			border: 1px solid var(--border);
			border-radius: 8px;
			padding: 0.75rem 1rem;
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: end;
		}
		.grow {
			flex: 1;
			min-width: 10rem;
		}
		/* Labels at the top, so a hint under one field doesn't lift its label. */
		.row.top {
			align-items: start;
		}
		/* A grid, so every rule's columns line up with the default rule's, which has
		   no Remove button. */
		.rule {
			display: grid;
			grid-template-columns: minmax(8rem, 12rem) minmax(10rem, 1fr) 7rem 7rem 5.5rem;
			gap: 0.6rem;
			align-items: end;
		}
		@media (max-width: 40rem) {
			.rule {
				grid-template-columns: 1fr 1fr;
			}
		}
		.mono {
			font-family: ui-monospace, monospace;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		button.small {
			padding: 0.2rem 0.6rem;
			font-size: var(--text-sm);
		}
	}
</style>
