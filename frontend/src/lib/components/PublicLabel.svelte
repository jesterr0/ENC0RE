<script lang="ts">
	// A claim's public label: free text its owner typed ("REPACK"), so it is
	// isolated (bdi) from the text around it.
	let { label }: { label: string | null } = $props();
</script>

{#if label}<span class="public-label"><span class="visually-hidden">Label: </span><bdi>{label}</bdi></span>{/if}

<style>
	@layer components {
		.public-label {
			display: inline-block;
			max-inline-size: 100%;
			padding: 0 0.45rem;
			border: 1px solid var(--border);
			border-radius: var(--radius, 0.5rem);
			font-size: var(--text-sm);
			font-weight: 600;
			overflow-wrap: anywhere;
		}
	}
</style>
