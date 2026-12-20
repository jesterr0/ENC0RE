import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';
import { thirdPartyLicenses } from './third-party-licenses.ts';

// The core serves this build as a single-page app (see core/src/web/static_files.rs),
// so every unknown path falls back to index.html.
// `pnpm dev` proxies to the core at ENC0RE_DEV_CORE, else http://localhost:8417.
const core = process.env.ENC0RE_DEV_CORE || 'http://localhost:8417';

export default defineConfig({
	plugins: [
		thirdPartyLicenses(),
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			adapter: adapter({ fallback: 'index.html' })
		})
	],
	optimizeDeps: {
		// Title details can first load these through a client-side navigation.
		include: ['@lucide/svelte/icons/copy', '@lucide/svelte/icons/external-link']
	},
	server: {
		// `pnpm dev` talks to a core started with `cargo run -- web --port 8417` (in core/),
		// or the one ENC0RE_DEV_CORE names (e.g. http://localhost:8081).
		// /media is what the core serves from its media directory: the logo, favicon,
		// avatars, and the site, theme and personal CSS. Without it they 404 in dev.
		proxy: { '/api': core, '/media': core }
	}
});
