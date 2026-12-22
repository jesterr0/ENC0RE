import { api, type Branding } from './api.ts';
import { setSiteScheme } from './scheme.svelte.ts';

// Site branding, loaded once by the root layout (the endpoint is public, so the
// login page is branded too). Colours come from the theme stylesheets, which
// the root layout points at with lib/sheets.ts once branding and session load.
export const brand = $state<{ info: Branding | null }>({ info: null });

const NAME_KEY = 'site-name';

/** Store branding returned by the server. */
export function applyBranding(info: Branding) {
	brand.info = info;
	setSiteScheme(info.default_scheme);
	try {
		localStorage.setItem(NAME_KEY, info.site_name);
	} catch {
		// Storage off: the tab shows "Loading…" until branding loads.
	}
}

/** The site name branding gave on this browser's last visit, for the tab title
 * until branding loads (app.html sets it before first paint). */
export function cachedSiteName(): string | null {
	try {
		return localStorage.getItem(NAME_KEY);
	} catch {
		return null;
	}
}

export async function loadBranding() {
	applyBranding(await api.branding());
}
