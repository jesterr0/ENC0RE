<script lang="ts">
	// A split pill for an outside ID: the label opens the site in a new tab, the
	// icon beside it copies the ID. The ID itself shows only in the copy button's
	// tooltip and accessible name ("Copy the TMDB ID 1420"): members paste IDs
	// into forms far more often than they read them.
	// Stable hook for custom CSS (docs/operating/theming.md): .external-id[data-site].
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import CopyButton from './CopyButton.svelte';

	let { site, href, id }: { /** "TMDB", "IMDb". */ site: string; href: string; id: string } = $props();
</script>

<span class="external-id" data-site={site.toLowerCase()}>
	<a {href} rel="noopener noreferrer" target="_blank"
		><ExternalLink aria-hidden="true" />{site}<span class="visually-hidden"> (opens in a new tab)</span></a
	>
	<CopyButton text={id} label={`Copy the ${site} ID ${id}`} />
</span>

<style>
	@layer components {
		.external-id {
			display: inline-flex;
			align-items: stretch;
			border: 1px solid var(--border);
			border-radius: 999px;
			font-size: var(--text-sm);
		}
		a {
			display: inline-flex;
			align-items: center;
			gap: 0.3rem;
			padding: 0.15rem 0.55rem 0.15rem 0.6rem;
			border-start-start-radius: 999px;
			border-end-start-radius: 999px;
			color: var(--text);
			font-weight: 600;
			text-decoration: none;
		}
		a:hover,
		a:focus-visible {
			background: var(--row);
		}
		a :global(svg) {
			inline-size: 0.85rem;
			block-size: 0.85rem;
			color: var(--muted);
		}
		.external-id :global(.copy) {
			border-inline-start: 1px solid var(--border);
		}
		.external-id :global(.copy-button) {
			border: 0;
			border-radius: 0 999px 999px 0;
			padding-inline: 0.45rem 0.55rem;
		}
		.external-id :global(.copy-button:hover),
		.external-id :global(.copy-button:focus-visible) {
			background: var(--row);
		}
	}
</style>
