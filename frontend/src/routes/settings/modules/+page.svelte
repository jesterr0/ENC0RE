<script lang="ts">
	// Settings → Modules: the features a group switches on (each card loads and saves itself).
	import ContributionSettings from '#lib/ContributionSettings.svelte';
	import ToolsSettings from '#lib/ToolsSettings.svelte';
	import ForumSettings from '#lib/ForumSettings.svelte';
	import RequestSettings from '#lib/RequestSettings.svelte';
	import { isAdmin } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	const admin = $derived(isAdmin(session.info?.user?.role));
</script>

{#if admin}
	<ContributionSettings />
	<ToolsSettings />
{/if}

<ForumSettings />

{#if admin}
	<RequestSettings />
{/if}
