<script lang="ts">
	import { page } from '$app/state';
	import OneTimeLinkPage from '#lib/OneTimeLinkPage.svelte';
</script>

{#key page.params.token}
	<OneTimeLinkPage token={page.params.token ?? ''} expect="password_reset" />
{/key}
