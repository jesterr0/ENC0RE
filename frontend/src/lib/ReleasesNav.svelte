<script lang="ts">
	// Sub-navigation of the Releases pages. Members see only the list, so they get none.
	import { page } from '$app/state';
	import { session } from '#lib/session.svelte.ts';

	const LINKS = [
		{ href: '/releases', label: 'All releases' },
		{ href: '/releases/review', label: 'Review' },
		{ href: '/releases/requests', label: 'Requests' },
		{ href: '/releases/sources', label: 'Sources' },
		{ href: '/releases/jobs', label: 'Jobs' },
		{ href: '/releases/deliveries', label: 'Deliveries' }
	];
</script>

{#if session.info?.user?.role === 'manager'}
	<nav aria-label="Releases" class="subnav">
		{#each LINKS as link (link.href)}
			<a href={link.href} aria-current={page.url.pathname === link.href ? 'page' : undefined}
				>{link.label}</a
			>
		{/each}
	</nav>
{/if}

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
