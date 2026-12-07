<script lang="ts">
	// A TMDB poster at a 2:3 ratio, or a neutral placeholder when there is none.
	// Decorative by default (alt=""): the title is always printed next to it.
	import { posterSrcset, posterUrl } from './tmdb.ts';

	let {
		path,
		sizes,
		alt = '',
		priority = 'lazy'
	}: {
		path: string | null;
		/** How wide the poster renders, for srcset (e.g. "11rem"). */
		sizes: string;
		alt?: string;
		/** high: the page's main image; eager: above the fold; lazy: everything else. */
		priority?: 'high' | 'eager' | 'lazy';
	} = $props();
</script>

{#if path}
	<img
		class="poster"
		src={posterUrl(path)}
		srcset={posterSrcset(path)}
		{sizes}
		{alt}
		width="342"
		height="513"
		loading={priority === 'lazy' ? 'lazy' : undefined}
		fetchpriority={priority === 'high' ? 'high' : undefined}
		decoding="async"
		referrerpolicy="no-referrer"
	/>
{:else}
	<svg class="poster placeholder" viewBox="0 0 24 36" role={alt ? 'img' : undefined} aria-label={alt || undefined}
		aria-hidden={alt ? undefined : 'true'}>
		<rect x="7" y="13" width="10" height="10" rx="1.5" />
		<path d="M10 16.5 14 18l-4 1.5Z" />
	</svg>
{/if}

<style>
	@layer components {
		.poster {
			display: block;
			inline-size: 100%;
			block-size: auto;
			aspect-ratio: 2 / 3;
			object-fit: cover;
			border-radius: var(--radius-sm);
			background: var(--row);
		}
		.placeholder {
			fill: none;
			stroke: var(--subtle);
			stroke-width: 0.6;
			stroke-linejoin: round;
		}
		.placeholder path {
			fill: var(--subtle);
			stroke: none;
		}
	}
</style>
