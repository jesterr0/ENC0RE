<script lang="ts">
	import { page } from '$app/state';
	import TitleView from '#lib/TitleView.svelte';

	const mediaType = $derived(page.params.media_type === 'movie' ? 'movie' : 'tv');
	const tmdbId = $derived(Number(page.params.tmdb_id));
</script>

{#key `${mediaType}:${tmdbId}`}
	<TitleView {mediaType} {tmdbId} />
{/key}
