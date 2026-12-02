import { api, type Branding } from './api.ts';
import { setSiteScheme } from './scheme.svelte.ts';

// Site branding, loaded once by the root layout (the endpoint is public, so the
// login page is branded too). Colours come from the theme stylesheets, which
// the root layout points at with lib/sheets.ts once branding and session load.
export const brand = $state<{ info: Branding | null }>({ info: null });

/** Store branding returned by the server. */
export function applyBranding(info: Branding) {
	brand.info = info;
	setSiteScheme(info.default_scheme);
}

export async function loadBranding() {
	applyBranding(await api.branding());
}
