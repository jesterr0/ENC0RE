<script lang="ts">
	// Settings is a page per tab (Group, Variants, Releases, …), like Releases. The
	// layout holds the title, the managers-only guard and the tab links; each tab
	// page loads and saves its own cards.
	import type { Snippet } from 'svelte';
	import SettingsNav from '#lib/SettingsNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	let { children }: { children: Snippet } = $props();
</script>

<main>
	<h1>Settings</h1>
	{#if session.info?.user?.role !== 'manager'}
		<p class="error">Managers only.</p>
	{:else}
		<SettingsNav />
		{@render children()}
	{/if}
</main>

<style>
	@layer components {
		main {
			--page-width: 60rem;
			display: grid;
			gap: 1.5rem;
		}
	}
</style>
