// Theme stylesheets. app.html has three <link rel="stylesheet" data-layer> slots
// at the start of <body>: site CSS, then the visitor's theme, then the member's
// personal CSS. Being in <body> puts them after every <head> sheet (including
// the ones Vite adds per route), so on equal specificity they win.
//
// Their URLs are cached in localStorage, and an inline script in app.html sets
// them before first paint, so a themed site does not flash the default colours.

import type { Branding, Palette, SessionInfo } from './api.ts';
import { buttonsFollowAccent } from './palette.ts';

type Layer = 'site' | 'theme' | 'user';
type Sheets = Record<Layer, string | null>;

const LAYERS: Layer[] = ['site', 'theme', 'user'];
const KEY = 'theme-sheets';

let current: Sheets = { site: null, theme: null, user: null };
// Unsaved CSS shown in place of a slot while an editor is open.
let preview: HTMLStyleElement | null = null;
const overrides = new Map<Layer, HTMLStyleElement>();

/** Appearance theme_id meaning "the built-in theme, whatever the site default". */
export const BUILTIN_THEME = 0;

/** The theme this visitor sees (null: built-in): their own pick if it still exists, else the site default. */
export function activeThemeId(branding: Branding, session: SessionInfo | null): number | null {
	const mine = session?.appearance?.theme_id ?? null;
	if (mine === BUILTIN_THEME) return null;
	if (mine !== null && branding.themes.some((t) => t.id === mine)) return mine;
	return branding.default_theme_id;
}

export function sheetsFor(branding: Branding, session: SessionInfo | null): Sheets {
	const id = activeThemeId(branding, session);
	return {
		site: branding.site_css_url,
		theme: branding.themes.find((t) => t.id === id)?.css_url ?? null,
		user: branding.personal_css ? (session?.appearance?.css_url ?? null) : null
	};
}

function slot(layer: Layer): HTMLLinkElement {
	let link = document.querySelector<HTMLLinkElement>(`link[data-layer="${layer}"]`);
	if (!link) {
		// app.html normally has them; keep the order if one is missing.
		link = document.createElement('link');
		link.rel = 'stylesheet';
		link.dataset.layer = layer;
		const after = LAYERS.slice(0, LAYERS.indexOf(layer))
			.map((l) => document.querySelector(`link[data-layer="${l}"]`))
			.findLast(Boolean);
		if (after) after.after(link);
		else document.body.prepend(link);
	}
	return link;
}

function set(link: HTMLLinkElement, url: string | null) {
	if (url) {
		if (link.getAttribute('href') !== url) link.href = url;
		link.disabled = false;
	} else {
		link.removeAttribute('href');
		link.disabled = true;
	}
}


/** Point the three slots at these stylesheets and remember them for the next load. */
export function applySheets(sheets: Sheets) {
	current = sheets;
	for (const layer of LAYERS) {
		const link = slot(layer);
		set(link, sheets[layer]);
		if (overrides.has(layer) || (layer === 'theme' && preview)) link.disabled = true;
	}
	try {
		localStorage.setItem(KEY, JSON.stringify(sheets));
	} catch {
		// Site data blocked: themes still apply, after a flash of the defaults.
	}
}

// ---------------------------------------------------------------- preview

/** Paint a palette onto :root as inline custom properties (they beat every sheet). */
export function paintPalette(palette: Palette | null) {
	const style = document.documentElement.style;
	for (let i = style.length - 1; i >= 0; i--) {
		const prop = style[i];
		if (/^--.+-(light|dark)$/.test(prop)) style.removeProperty(prop);
	}
	if (!palette) return;
	for (const scheme of ['light', 'dark'] as const) {
		for (const [token, color] of Object.entries(palette[scheme])) {
			if (color) style.setProperty(`--${token}-${scheme}`, color);
		}
		if (buttonsFollowAccent(palette[scheme])) {
			style.setProperty(`--button-${scheme}`, `var(--accent-${scheme})`);
			style.setProperty(`--button-text-${scheme}`, `var(--accent-text-${scheme})`);
		}
	}
}

/**
 * Show an unsaved theme in place of the active one: its palette inline, its CSS
 * (already accepted by the server's check) in the theme slot's position.
 * null ends the preview.
 */
export function previewTheme(theme: { palette: Palette; css: string } | null) {
	const link = slot('theme');
	if (!theme) {
		preview?.remove();
		preview = null;
		paintPalette(null);
		set(link, current.theme);
		return;
	}
	link.disabled = true;
	paintPalette(theme.palette);
	if (!preview) {
		preview = document.createElement('style');
		preview.dataset.layer = 'preview';
		link.after(preview);
	}
	preview.textContent = theme.css;
}

/** Replace one slot's CSS with unsaved text (personal or site CSS editors). null restores it. */
export function previewLayer(layer: 'site' | 'user', css: string | null) {
	const link = slot(layer);
	let style = overrides.get(layer);
	if (css === null) {
		style?.remove();
		overrides.delete(layer);
		set(link, current[layer]);
		return;
	}
	link.disabled = true;
	if (!style) {
		style = document.createElement('style');
		style.dataset.layer = `${layer}-preview`;
		link.after(style);
		overrides.set(layer, style);
	}
	style.textContent = css;
}
