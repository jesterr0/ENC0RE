<script lang="ts">
	// Settings → Releases: how release sightings complete claims, and the copy of
	// TMDB-Service's catalog.
	import { tick } from 'svelte';
	import Hint from '#lib/components/Hint.svelte';
	import { api, type CatalogStatus, type Group, type ManualCompletionRole } from '#lib/api.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';
	import { ago, dateTime } from '#lib/format.ts';

	let group = $state<Group | null>(null);
	// Loading errors. Results of actions appear beside the control used (feedback.svelte.ts).
	let error = $state<string | null>(null);
	const feedback = new Feedback();

	// Matching
	let groupTags = $state('');
	let manualCompletionRole = $state<ManualCompletionRole>('manager');
	let tolerance = $state<number | null | undefined>(0);
	let untagged = $state<Group['untagged']>('review');

	// Catalog copy from TMDB-Service
	// Svelte binds number inputs as numbers; an empty input gives null/undefined.
	let refreshHours = $state<number | null | undefined>(6);
	let catalog = $state<CatalogStatus | null>(null);

	function load(g: Group) {
		group = g;
		manualCompletionRole = g.manual_completion_role;
		groupTags = g.group_tags.join(', ');
		tolerance = g.tolerance_hours;
		untagged = g.untagged;
		refreshHours = g.catalog_refresh_hours;
	}

	$effect(() => {
		(async () => {
			try {
				load(await api.group());
				if (window.location.hash === '#catalog-heading') {
					await tick();
					document.getElementById('catalog-heading')?.scrollIntoView();
				}
				catalog = await api.catalogStatus();
			} catch (e) {
				error = (e as Error).message;
			}
		})();
	});

	const run = (fn: () => Promise<unknown>, message?: string) => feedback.run(fn, message);

	function saveMatching(event: SubmitEvent) {
		event.preventDefault();
		const tags = groupTags
			.split(',')
			.map((t) => t.trim())
			.filter(Boolean);
		run(
			async () =>
				load(
					await api.updateGroup({
						group_tags: tags,
						untagged,
						tolerance_hours: typeof tolerance === 'number' && tolerance >= 0 ? tolerance : 0
					})
				),
			'Matching settings saved. Sightings in review are matched again.'
		);
	}

	function saveManualCompletion(event: SubmitEvent) {
		event.preventDefault();
		run(async () => {
			group = await api.updateGroup({ manual_completion_role: manualCompletionRole });
			manualCompletionRole = group.manual_completion_role;
		}, 'Manual completion permission saved.');
	}

	function saveCatalog(event: SubmitEvent) {
		event.preventDefault();
		const hours = typeof refreshHours === 'number' && refreshHours >= 1 ? Math.round(refreshHours) : 6;
		run(async () => load(await api.updateGroup({ catalog_refresh_hours: hours })), 'Saved.');
	}

	function copyNow() {
		run(async () => {
			catalog = await api.requestCatalogRefresh();
		}, 'Requested. The worker starts the copy within a minute.');
	}
</script>

<div class="tab" {@attach feedback.track}>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<FeedbackLine {feedback} at="top" />

	{#if group}
		<form class="card stack" onsubmit={saveMatching} aria-labelledby="matching-heading" data-feedback="matching">
			<h2 id="matching-heading">Release matching</h2>
			<p class="muted">
				How sightings from release sources complete claims. Sources themselves are managed under
				<a href="/releases/sources">Releases → Sources</a>.
			</p>
			<div class="fields">
				<div class="field">
					<label for="group-tags">The group's release tags</label>
					<input id="group-tags" bind:value={groupTags} placeholder="e.g. GRP, GRP-X" autocomplete="off"
						aria-describedby="group-tags-hint" />
					<small id="group-tags-hint" class="muted">
						Comma-separated, any case. Until this is set, every sighting waits for review.
					</small>
				</div>
				<div class="field">
					<label for="untagged">Names without a group tag</label>
					<select id="untagged" bind:value={untagged} aria-describedby="untagged-hint">
						<option value="review">Send to review</option>
						<option value="ignore">Ignore</option>
					</select>
					<small id="untagged-hint" class="muted">
						Ignore them if the group always tags its releases: an untagged name is someone else's.
					</small>
				</div>
				<div class="field">
					<label for="tolerance">Tolerance window (hours)</label>
					<input id="tolerance" type="number" inputmode="decimal" min="0" max="168" step="0.5"
						bind:value={tolerance} aria-describedby="tolerance-hint" />
					<small id="tolerance-hint" class="muted">
						A release published this close to a claim's creation goes to review. 0: none.
					</small>
				</div>
			</div>
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="matching" />
		</form>

		<form class="card stack" onsubmit={saveManualCompletion} aria-labelledby="manual-completion-heading" data-feedback="manual-completion">
			<h2 id="manual-completion-heading">Manual claim completion</h2>
			<div class="field">
				<label for="manual-completion-role">Who can manually complete claims?</label>
				<select id="manual-completion-role" bind:value={manualCompletionRole} aria-describedby="manual-completion-hint">
					<option value="manager">Managers and administrators</option>
					<option value="admin">Administrators only</option>
				</select>
				<small id="manual-completion-hint" class="muted">
					This applies to manual completions and member completion requests in Releases → Review.
				</small>
			</div>
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="manual-completion" />
		</form>

		<form class="card stack" onsubmit={saveCatalog} aria-labelledby="catalog-heading" data-feedback="catalog">
			<h2 id="catalog-heading">Catalog</h2>
			<p class="muted">
				Titles, seasons and posters are copied from TMDB-Service on a schedule. Browse and Suggestions
				read that copy.
			</p>
			{#if catalog && !catalog.configured}
				<p class="error">No TMDB-Service is configured (<code>ENC0RE_CATALOG_DATABASE_URL</code>).</p>
			{:else if catalog}
				<p>
					{#if catalog.last_success_at}
						Last copy <Hint text={dateTime(catalog.last_success_at)}
							><time datetime={catalog.last_success_at}>{ago(catalog.last_success_at)}</time></Hint
						>: {catalog.title_count?.toLocaleString()} titles, {catalog.season_count?.toLocaleString()}
						seasons.
					{:else}
						Not copied yet.
					{/if}
					{#if catalog.last_error_at && (!catalog.last_success_at || catalog.last_error_at > catalog.last_success_at)}
						<span class="error">The last attempt failed {ago(catalog.last_error_at)}: {catalog.last_error}</span>
					{/if}
					{#if catalog.requested_at}<span class="muted">A copy has been requested.</span>{/if}
				</p>
			{/if}
			<div class="row">
			<div class="field">
				<label for="refresh-hours">Copy every (hours)</label>
				<input id="refresh-hours" type="number" inputmode="numeric" min="1" max="168" step="1"
					bind:value={refreshHours} aria-describedby="refresh-hint" />
				<small id="refresh-hint" class="muted">1 to 168. After a failed copy the worker tries again within 30 minutes.</small>
			</div>
			</div>
			<div class="row">
				<button type="submit">Save</button>
				<button type="button" class="secondary" onclick={copyNow}
					disabled={!catalog?.configured || !!catalog?.requested_at}>Copy now</button>
			</div>
			<FeedbackLine {feedback} at="catalog" />
		</form>
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

<style>
	@layer components {
		.tab {
			display: grid;
			gap: 1.5rem;
		}
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		/* Fields side by side, equal width, tops aligned: a hint under one must not push its neighbours down. */
		.fields {
			display: grid;
			grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
			gap: 0.6rem 1rem;
			align-items: start;
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: end;
		}
	}
</style>
