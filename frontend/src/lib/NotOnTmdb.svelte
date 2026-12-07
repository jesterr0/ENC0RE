<!-- Marks a season TMDB doesn't list. It shows because it has a claim or a
	release (decision 0002: a season number is the release's own numbering). -->
<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
</script>

<Hint text="TMDB doesn't list this season. It shows here because it has a claim or a release."
	><span class="season-unlisted">not on TMDB</span></Hint
>
