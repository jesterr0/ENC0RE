<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';

	import CountBadge, { type Count } from '#lib/components/CountBadge.svelte';

	let { label, links }: { label: string; links: { href: string; label: string; count?: Count }[] } = $props();
	const current = $derived(page.route.id ?? page.url.pathname);
</script>

<nav aria-label={label}>
	<select
		class="section-picker"
		aria-label={`${label} section`}
		value={links.some((link) => link.href === current) ? current : ''}
		onchange={(event) => goto(event.currentTarget.value)}
	>
		<option value="" disabled>Select a section</option>
		{#each links as link (link.href)}
			<option value={link.href}>{link.label}{link.count ? ` (${link.count.n})` : ''}</option>
		{/each}
	</select>
	<div class="subnav">
		{#each links as link (link.href)}
			<a href={link.href} aria-current={current === link.href ? 'page' : undefined}>
				{link.label}{#if link.count}{' '}<CountBadge count={link.count} />{/if}
			</a>
		{/each}
	</div>
</nav>

<style>
	@layer components {
		.subnav {
			display: flex;
			gap: 0.25rem;
			overflow-x: auto;
			white-space: nowrap;
			border-bottom: 1px solid var(--border);
		}
		.subnav a {
			padding: 0.4rem 0.8rem;
			text-decoration: none;
			color: var(--muted);
			border-bottom: 2px solid transparent;
		}
		.subnav a[aria-current='page'] {
			color: var(--text);
			font-weight: 600;
			border-bottom-color: var(--accent);
		}
		.section-picker {
			display: none;
		}
		@media (width < 48rem) {
			.subnav {
				display: none;
			}
			.section-picker {
				display: block;
				inline-size: 100%;
				min-block-size: 2.75rem;
			}
		}
	}
</style>
