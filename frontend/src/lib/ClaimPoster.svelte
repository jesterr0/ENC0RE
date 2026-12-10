<script lang="ts">
	// A claim's small poster, beside its title in lists (decorative: the title is
	// printed next to it). A neutral placeholder keeps rows aligned when TMDB has none.
	// Stable hook for custom CSS: .app-claim-poster.
	import Poster from './Poster.svelte';

	let { path, size = 'md' }: { path: string | null; size?: 'sm' | 'md' } = $props();
</script>

<span class={['app-claim-poster', size]}>
	<Poster {path} sizes={size === 'sm' ? '2rem' : '3rem'} />
</span>

<style>
	@layer components {
		.app-claim-poster {
			flex: none;
			display: block;
			inline-size: 3rem;
		}

		.app-claim-poster.sm {
			inline-size: 2rem;
		}
	}
</style>
