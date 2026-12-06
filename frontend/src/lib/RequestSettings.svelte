<script lang="ts">
	// Settings → Requests (docs/scope/request-sources.md): the strip of open requests
	// on the home page. Requests arrive through a release source's token (Releases →
	// Sources); unmatched ones are answered under Releases → Requests.
	import { api } from './api.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import { loadSession } from './session.svelte.ts';

	const feedback = new Feedback();
	let loaded = $state(false);
	let strip = $state(true);

	$effect(() => {
		api.requestSettings().then(
			(s) => {
				strip = s.strip;
				loaded = true;
			},
			(e) => feedback.show('error', (e as Error).message)
		);
	});

	function save(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			strip = (await api.updateRequestSettings({ strip })).strip;
			await loadSession();
		}, 'Saved.');
	}
</script>

<form class="card stack" aria-labelledby="requests-settings-heading" onsubmit={save} {@attach feedback.track}>
	<div>
		<h2 id="requests-settings-heading">Requests</h2>
		<p class="muted">
			Tracker requests come from a release source whose adapter sends them. Members see them on the
			Requests page, as a badge in Browse and Suggestions, and on the title page.
		</p>
	</div>
	{#if loaded}
		<label class="inline">
			<input type="checkbox" bind:checked={strip} />
			Show the five best open requests on the home page
		</label>
		<div><button type="submit">Save</button></div>
		<FeedbackLine {feedback} />
	{/if}
</form>
