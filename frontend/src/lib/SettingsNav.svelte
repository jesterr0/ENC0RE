<script lang="ts">
	import { page } from '$app/state';

	let { links }: { links: { href: string; label: string }[] } = $props();
</script>

<nav aria-label="Settings" class="subnav">
	{#each links as link (link.href)}
		<a href={link.href} aria-current={page.url.pathname === link.href ? 'page' : undefined}
			>{link.label}</a
		>
	{/each}
</nav>

<style>
	@layer components {
		.subnav {
			display: flex;
			gap: 0.25rem;
			flex-wrap: wrap;
			border-bottom: 1px solid var(--border);
		}
		.subnav a {
			padding: 0.4rem 0.8rem;
			text-decoration: none;
			color: var(--muted);
			border-bottom: 2px solid transparent;
			margin-bottom: -1px;
		}
		.subnav a[aria-current='page'] {
			color: var(--text);
			font-weight: 600;
			border-bottom-color: var(--accent);
		}
	}
</style>
