import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';
import { thirdPartyLicenses } from './third-party-licenses.ts';

// The backend serves this build as a single-page app (see backend/src/enc0re/web/app.py),
// so every unknown path falls back to index.html.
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
		// `pnpm dev` talks to a backend started with `uv run enc0re web --port 8080`.
		// /media is what the backend serves from its media directory: the logo, favicon,
		// avatars, and the site, theme and personal CSS. Without it they 404 in dev.
		proxy: { '/api': 'http://localhost:8080', '/media': 'http://localhost:8080' }
	}
});
