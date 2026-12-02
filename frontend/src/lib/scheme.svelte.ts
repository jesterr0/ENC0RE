// Colour scheme: the site default comes from branding (dark, light, or system);
// a visitor can override it in this browser, and a signed-in member's override
// is stored on their account (applyAccountScheme) so it follows them. Both live in localStorage so the
// inline script in app.html can apply them before first paint, and both are
// written to <meta name="color-scheme">, which app.css maps to color-scheme.

export type SiteScheme = 'dark' | 'light' | 'system';
type Meta = 'dark' | 'light' | 'light dark';

const OVERRIDE_KEY = 'color-scheme';
const SITE_KEY = 'site-color-scheme';
const prefersDark = typeof window === 'undefined' ? null : window.matchMedia('(prefers-color-scheme: dark)');

export const scheme = $state<{ site: Meta; override: 'dark' | 'light' | null; systemDark: boolean }>({
	site: 'dark',
	override: null,
	systemDark: prefersDark?.matches ?? true
});

function read(key: string): string | null {
	try {
		return localStorage.getItem(key);
	} catch {
		return null;
	}
}

function write(key: string, value: string | null) {
	try {
		if (value === null) localStorage.removeItem(key);
		else localStorage.setItem(key, value);
	} catch {
		// Site data blocked: the scheme still applies for this page view.
	}
}

function paint() {
	const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
	if (meta) meta.content = scheme.override ?? scheme.site;
	// The scheme actually shown, for Tailwind's dark: variant and custom CSS.
	document.documentElement.dataset.scheme = rendered();
}

/** The scheme the page renders now. */
export function rendered(): 'dark' | 'light' {
	const value = scheme.override ?? scheme.site;
	if (value === 'light dark') return scheme.systemDark ? 'dark' : 'light';
	return value;
}

/** Called with the branding's default; cached for the next page load. */
export function setSiteScheme(value: SiteScheme) {
	scheme.site = value === 'system' ? 'light dark' : value;
	write(SITE_KEY, scheme.site);
	paint();
}

/**
 * Flip to the opposite of what is shown. Flipping back to the site default
 * clears the override instead of storing it, so a later change to the site
 * default (or, under "system", to the OS setting) still reaches this browser.
 */
export function toggleScheme(): 'dark' | 'light' | null {
	const target = rendered() === 'dark' ? 'light' : 'dark';
	const base = scheme.site === 'light dark' ? (scheme.systemDark ? 'dark' : 'light') : scheme.site;
	setOverride(target === base ? null : target);
	return scheme.override;
}

/** The override stored on a signed-in member's account (null: the site default). */
export function applyAccountScheme(value: 'dark' | 'light' | null) {
	if (value !== scheme.override) setOverride(value);
}

function setOverride(value: 'dark' | 'light' | null) {
	scheme.override = value;
	write(OVERRIDE_KEY, value);
	paint();
}

function load() {
	const site = read(SITE_KEY);
	if (site === 'dark' || site === 'light' || site === 'light dark') scheme.site = site;
	const override = read(OVERRIDE_KEY);
	scheme.override = override === 'dark' || override === 'light' ? override : null;
	paint();
}

/** Once, from the root layout. */
export function initScheme() {
	load();
	prefersDark?.addEventListener('change', (e) => {
		scheme.systemDark = e.matches;
		paint();
	});
	// Another tab changed the override or the cached site default.
	window.addEventListener('storage', (e) => {
		if (e.key === OVERRIDE_KEY || e.key === SITE_KEY || e.key === null) load();
	});
}
