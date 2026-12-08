<script lang="ts">
	import { page } from '$app/state';
	import Checklist from './Checklist.svelte';

	const id = $derived(Number(page.params.id));
</script>

{#key id}
	<Checklist {id} />
{/key}
