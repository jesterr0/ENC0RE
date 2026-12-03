<!-- Marks a unit a manager blocked new claims on; the reason is its tooltip
	(docs/scope/blocked-titles.md). -->
<script lang="ts">
	let { reason }: { reason: string } = $props();
</script>

<span class="title-blocked-badge" title={reason}>Blocked<span class="visually-hidden">: {reason}</span></span>
