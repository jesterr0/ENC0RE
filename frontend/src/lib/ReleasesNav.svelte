<script lang="ts">
	// Sub-navigation for the manager's release automation pages.
	import { page } from '$app/state';

	const LINKS = [
		{ href: '/releases', label: 'Review' },
		{ href: '/releases/sources', label: 'Sources' },
		{ href: '/releases/deliveries', label: 'Deliveries' }
	];
</script>

<nav aria-label="Release automation" class="subnav">
	{#each LINKS as link (link.href)}
		<a href={link.href} aria-current={page.url.pathname === link.href ? 'page' : undefined}
			>{link.label}</a
		>
	{/each}
</nav>

<style>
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
</style>
