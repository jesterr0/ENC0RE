<script lang="ts">
	import { page } from '$app/state';
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import type { Snippet } from 'svelte';
	import SettingsNav from '#lib/SettingsNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	let { children }: { children: Snippet } = $props();
	const admin = $derived(isAdmin(session.info?.user?.role));
	const links = $derived([
		{ href: '/settings/overview', label: 'Overview' },
		...(admin ? [{ href: '/settings', label: 'Group' }] : []),
		{ href: '/settings/variants', label: 'Variants' },
		...(admin ? [{ href: '/settings/releases', label: 'Releases' }] : []),
		{ href: '/settings/jobs', label: 'Jobs' },
		...(admin || session.info?.forum_enabled
			? [{ href: '/settings/modules', label: admin ? 'Modules' : 'Forum' }]
			: []),
		{ href: '/settings/moderation', label: 'Moderation' },
		...(admin ? [{ href: '/settings/appearance', label: 'Appearance' }] : [])
	]);
	const allowed = $derived(links.some((link) => link.href === page.route.id));
</script>

<main>
	<h1>Settings</h1>
	{#if !isStaff(session.info?.user?.role)}
		<p class="error">Staff only.</p>
	{:else}
		<SettingsNav {links} />
		{#if allowed}
			{@render children()}
		{:else}
			<p class="error">Admin permission required.</p>
		{/if}
	{/if}
</main>

<style>
	@layer components {
		main {
			display: grid;
			gap: 1rem;
		}
		h1 {
			margin-block: 0.75rem 0;
		}
	}
</style>
