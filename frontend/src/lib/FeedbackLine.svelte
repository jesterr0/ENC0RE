<script lang="ts">
	// One place a Feedback message can appear (see feedback.svelte.ts). The live
	// region is always in the page so screen readers announce what appears in it.
	import type { Feedback } from './feedback.svelte.ts';

	let { feedback, at = 'top' }: { feedback: Feedback; at?: string } = $props();
	const error = $derived(feedback.at === at ? feedback.error : null);
	const ok = $derived(feedback.at === at ? feedback.ok : null);
</script>

<div class="feedback" class:idle={!error && !ok} aria-live="polite">
	{#if error}<p class="error">{error}</p>{:else if ok}<p class="ok">{ok}</p>{/if}
</div>

<style>
	@layer components {
		.feedback p {
			margin: 0;
		}
		/* Out of the flow while empty, so it adds no gap; still in the accessibility tree. */
		.idle {
			position: absolute;
		}
	}
</style>
