<script lang="ts">
	// Settings → Moderation: member labels and blocked titles (each card loads and saves itself).
	import LabelSettings from '#lib/LabelSettings.svelte';
	import BlockSettings from '#lib/BlockSettings.svelte';
	import SuggestionRemovalList from '#lib/SuggestionRemovalList.svelte';
</script>

<LabelSettings />

<BlockSettings />

<SuggestionRemovalList view="removed" />
