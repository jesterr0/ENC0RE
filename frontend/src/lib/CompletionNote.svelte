<script lang="ts">
	// What completed a claim: the release, where it was seen, and when.
	import type { Completion } from './api.ts';
	import { dateTime } from './format.ts';

	let { completion }: { completion: Completion } = $props();
</script>

<span class="completion">
	{#if completion.release_name}
		Completed by
		{#if completion.url}
			<a href={completion.url} rel="noopener noreferrer" target="_blank"><code>{completion.release_name}</code></a>
		{:else}
			<code>{completion.release_name}</code>
		{/if}
		{#if completion.source}from {completion.source}{/if}
		{#if completion.published_at}
			<span class="muted">(published {dateTime(completion.published_at)})</span>
		{/if}
		{#if completion.mode === 'manual'}<span class="muted">· confirmed by a manager</span>{/if}
	{:else}
		Completed by a manager
	{/if}
</span>

<style>
	@layer components {
		code {
			overflow-wrap: anywhere;
		}
	}
</style>
