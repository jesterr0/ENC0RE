<script lang="ts">
	// The sign-in background (Settings → Branding): behind the sign-in page and the
	// invite and reset pages. A scrim in the page colour keeps text readable in
	// either scheme, and the page's <main class="on-picture"> becomes a panel.
	// Stable hooks for custom CSS: .app-sign-in-backdrop, main.on-picture.
	let { url }: { url: string } = $props();
</script>

<div class="app-sign-in-backdrop" style:background-image={`url("${url}")`} aria-hidden="true"></div>

<style>
	@layer components {
		.app-sign-in-backdrop {
			position: fixed;
			inset: 0;
			z-index: -1;
			background-position: center;
			background-size: cover;
		}

		.app-sign-in-backdrop::after {
			content: '';
			position: absolute;
			inset: 0;
			background: color-mix(in oklab, var(--bg) 45%, transparent);
		}

		:global(main.on-picture) {
			padding: var(--space-5);
			border-radius: var(--radius-lg, 0.75rem);
			background: color-mix(in oklab, var(--bg) 88%, transparent);
			box-shadow: 0 12px 40px rgb(0 0 0 / 0.3);
			backdrop-filter: blur(10px);
		}
	}
</style>
