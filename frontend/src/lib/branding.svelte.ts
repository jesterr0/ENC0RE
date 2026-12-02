import { api, type Branding, type Palette } from './api.ts';
import { setSiteScheme } from './scheme.svelte.ts';

// Site branding, loaded once by the root layout (the endpoint is public, so the
// login page is branded too). Palette values override the -light/-dark tokens
// declared in app.css, so light-dark() and the dark-mode fallback keep working.
export const brand = $state<{ info: Branding | null }>({ info: null });

/** Paint a palette onto :root without changing the stored branding (live preview). */
export function paintPalette(palette: Palette) {
	const style = document.documentElement.style;
	for (let i = style.length - 1; i >= 0; i--) {
		const prop = style[i];
		if (/^--.+-(light|dark)$/.test(prop)) style.removeProperty(prop);
	}
	for (const scheme of ['light', 'dark'] as const) {
		for (const [token, color] of Object.entries(palette[scheme])) {
			if (color) style.setProperty(`--${token}-${scheme}`, color);
		}
	}
}

/** Store branding returned by the server and paint its palette. */
export function applyBranding(info: Branding) {
	brand.info = info;
	paintPalette(info.palette);
	setSiteScheme(info.default_scheme);
}

export async function loadBranding() {
	applyBranding(await api.branding());
}
