<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	// Sub-navigation of the Releases pages. Members see only the list, so they get none.
	import SectionNav from './SectionNav.svelte';
	import { reviewCount } from '#lib/attention.svelte.ts';
	import { session } from '#lib/session.svelte.ts';

	const links = $derived([
		{ href: '/releases', label: 'All releases' },
		{ href: '/releases/review', label: 'Review', count: reviewCount() },
		{ href: '/releases/requests', label: 'Requests' },
		{ href: '/releases/sources', label: 'Sources' },
		{ href: '/releases/deliveries', label: 'Deliveries' }
	]);
</script>

{#if isStaff(session.info?.user?.role)}
	<SectionNav label="Releases" {links} />
{/if}
