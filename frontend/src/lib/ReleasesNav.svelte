<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	// Sub-navigation of the Releases pages. Members see only the list, so they get none.
	import SectionNav from './SectionNav.svelte';
	import { session } from '#lib/session.svelte.ts';

	const LINKS = [
		{ href: '/releases', label: 'All releases' },
		{ href: '/releases/review', label: 'Review' },
		{ href: '/releases/requests', label: 'Requests' },
		{ href: '/releases/sources', label: 'Sources' },
		{ href: '/releases/deliveries', label: 'Deliveries' }
	];
</script>

{#if isStaff(session.info?.user?.role)}
	<SectionNav label="Releases" links={LINKS} />
{/if}
