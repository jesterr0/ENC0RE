<script lang="ts" generics="T extends string">
	// A small view switch: one pressed button out of a few (Cards / Table, Mine / Everyone).
	// Buttons with aria-pressed in a labelled group; not tabs, as there are no tab panels.
	// Stable hooks for custom CSS: .app-segmented, its buttons' [aria-pressed='true'].
	import type { Component } from 'svelte';

	let {
		value,
		options,
		label,
		onchange
	}: {
		value: T;
		options: { value: T; label: string; icon?: Component<{ class?: string; 'aria-hidden'?: boolean | 'true' }> }[];
		label: string;
		onchange: (value: T) => void;
	} = $props();
</script>

<div class="app-segmented inline-flex items-center gap-0.5 rounded-lg bg-(--row) p-0.5" role="group" aria-label={label}>
	{#each options as option (option.value)}
		<button
			type="button"
			data-slot="segmented-item"
			aria-pressed={value === option.value}
			onclick={() => onchange(option.value)}
			class="inline-flex h-7 items-center gap-1.5 rounded-md border border-transparent px-2.5 text-sm font-medium whitespace-nowrap text-(--muted) transition-colors outline-none hover:text-(--text) focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:border-(--border) aria-pressed:bg-(--raised) aria-pressed:text-(--text) aria-pressed:shadow-sm"
		>
			{#if option.icon}<option.icon class="size-4" aria-hidden="true" />{/if}
			{option.label}
		</button>
	{/each}
</div>
