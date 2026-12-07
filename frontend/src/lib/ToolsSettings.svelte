<script lang="ts">
	// Settings → Tools (docs/scope/tools.md): the module switch and whether
	// members confirm they're up to date. Reachable while the module is off.
	import { api, type ToolsSettings } from './api.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import { loadSession } from './session.svelte.ts';

	const feedback = new Feedback();
	let current = $state<ToolsSettings | null>(null);
	let enabled = $state(false);
	let acknowledgments = $state(true);

	function load(s: ToolsSettings) {
		current = s;
		enabled = s.enabled;
		acknowledgments = s.acknowledgments;
	}

	$effect(() => {
		api.toolsSettings().then(load, (e) => feedback.show('error', (e as Error).message));
	});

	function save(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			load(await api.updateToolsSettings({ enabled, acknowledgments }));
			// The nav link and its count come with the session.
			await loadSession();
		}, 'Tools settings saved.');
	}
</script>

<form class="card stack" onsubmit={save} aria-labelledby="tools-heading" {@attach feedback.track}>
	<h2 id="tools-heading">Tools</h2>
	<p class="muted">
		A list of the group's tools with their downloads and versions. Managers publish releases with a
		changelog; members can confirm they run the newest one. Off: the Tools page is hidden and the tools are
		kept.
	</p>
	{#if current}
		<label class="inline"><input type="checkbox" bind:checked={enabled} /> Tools module</label>
		<label class="inline">
			<input type="checkbox" bind:checked={acknowledgments} />
			Members confirm they're up to date (a count on the Tools link, important updates highlighted)
		</label>
		{#if enabled}<p><a href="/tools">Open Tools</a></p>{/if}
		<div><button type="submit">Save</button></div>
	{/if}
	<FeedbackLine {feedback} />
</form>

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		p {
			margin: 0;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
	}
</style>
