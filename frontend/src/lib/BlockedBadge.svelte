<!-- Marks a unit a manager blocked new claims on; the reason is its tooltip
	(docs/scope/blocked-titles.md). -->
<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	let { reason }: { reason: string } = $props();
</script>

<Hint text={reason}><span class="title-blocked-badge">Blocked<span class="visually-hidden">: {reason}</span></span></Hint>
