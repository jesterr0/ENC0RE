<script lang="ts">
	// Settings → Appearance: branding, themes and CSS (each card loads and saves itself).
	import BrandingSettings from '#lib/BrandingSettings.svelte';
	import ThemeSettings from '#lib/ThemeSettings.svelte';
	import { brand } from '#lib/branding.svelte.ts';
</script>

{#if brand.info}
	<BrandingSettings />

	<ThemeSettings />
{/if}
