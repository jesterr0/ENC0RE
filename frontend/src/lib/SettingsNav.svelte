<script lang="ts">
	// Sub-navigation of the Settings pages (managers only; the layout shows it to no one else).
	import { page } from '$app/state';

	const LINKS = [
		{ href: '/settings/overview', label: 'Overview' },
		{ href: '/settings', label: 'Group' },
		{ href: '/settings/variants', label: 'Variants' },
		{ href: '/settings/releases', label: 'Releases' },
		{ href: '/settings/jobs', label: 'Jobs' },
		{ href: '/settings/modules', label: 'Modules' },
		{ href: '/settings/moderation', label: 'Moderation' },
		{ href: '/settings/appearance', label: 'Appearance' }
	];
</script>

<nav aria-label="Settings" class="subnav">
	{#each LINKS as link (link.href)}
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
