<script lang="ts">
	import { calendarDate } from '#lib/format.ts';
	import type { BrowseItem } from './api.ts';
	import { suggestionLabel } from './work.ts';

	let { items }: { items: BrowseItem[] } = $props();
	const head = $derived(items[0]);
</script>

{#snippet reason(item: BrowseItem)}
	<span>{suggestionLabel(item)}</span>
	{#if item.reason === 'requested' && item.request}
		<span class="subtle"> · {item.request.source}</span>
	{:else if item.reason === 'recent' && item.available_on}
		<time class="subtle" datetime={item.available_on}>
			· {calendarDate(item.available_on, {
				month: 'short', day: 'numeric'
			})}
		</time>
	{/if}
{/snippet}

{#if items.length === 1}
	<p class="detail">{@render reason(head)}</p>
{:else}
	<details class="detail">
		<summary>{suggestionLabel(head)} · +{items.length - 1} more</summary>
		<ul>
			{#each items as item (item.season_number)}
				<li>{@render reason(item)}</li>
			{/each}
		</ul>
	</details>
{/if}

<style>
	@layer components {
		.detail {
			font-size: var(--text-sm);
			margin: 0;
		}
		ul {
			padding-inline-start: 1rem;
			margin: 0.25rem 0;
		}
	}
</style>
