// Built-in palette and its contrast rules. DEFAULTS mirrors the -light/-dark
// values in src/app.css; keep both in step with the core's TOKENS (core/src/web/routes/branding.rs).

import { PALETTE_TOKENS, type Palette, type PaletteToken } from './api.ts';

export type Scheme = 'light' | 'dark';

export const DEFAULTS: Record<Scheme, Record<PaletteToken, string>> = {
	light: {
		bg: '#f2f2f1',
		surface: '#ffffff',
		raised: '#ffffff',
		row: '#f6f6f5',
		input: '#ffffff',
		text: '#1f1f1f',
		muted: '#555555',
		subtle: '#666666',
		border: '#d2d2d0',
		accent: '#3b6a3b',
		'accent-text': '#ffffff',
		button: '#3b6a3b',
		'button-text': '#ffffff',
		danger: '#b3261e'
	},
	dark: {
		bg: '#1f1f1f',
		surface: '#272727',
		raised: '#303030',
		row: '#2c2c2c',
		input: '#1b1b1b',
		text: '#d6d6d6',
		muted: '#ababab',
		subtle: '#959595',
		border: '#3d3d3d',
		accent: '#93bd93',
		'accent-text': '#142114',
		button: '#467a46',
		'button-text': '#ffffff',
		danger: '#f0a29b'
	}
};

export const LABELS: Record<PaletteToken, string> = {
	bg: 'Page background',
	surface: 'Cards and panels',
	raised: 'Dialogs and menus',
	row: 'Alternate table rows',
	input: 'Form fields',
	text: 'Text',
	muted: 'Secondary text',
	subtle: 'Hints and metadata',
	border: 'Borders',
	accent: 'Accent (links, focus)',
	'accent-text': 'Text on accent (older palettes)',
	button: 'Buttons',
	'button-text': 'Text on buttons',
	danger: 'Errors and warnings'
};

/** [foreground, background, minimum ratio] pairs checked against WCAG 1.4.3. */
export const PAIRS: [PaletteToken, PaletteToken, number][] = [
	['text', 'bg', 4.5],
	['text', 'surface', 4.5],
	['text', 'raised', 4.5],
	['text', 'row', 4.5],
	['text', 'input', 4.5],
	['muted', 'surface', 4.5],
	['muted', 'raised', 4.5],
	['muted', 'row', 4.5],
	['subtle', 'surface', 4.5],
	['subtle', 'row', 4.5],
	['accent', 'surface', 4.5],
	['accent', 'raised', 4.5],
	['button-text', 'button', 4.5],
	['danger', 'surface', 4.5],
	['danger', 'raised', 4.5]
];

export function emptyPalette(): Palette {
	return { light: {}, dark: {} };
}

/** #abc → #aabbcc (what <input type="color"> needs). */
export function fullHex(hex: string): string {
	return hex.length === 4 ? `#${[...hex.slice(1)].map((c) => c + c).join('')}` : hex;
}

function luminance(hex: string) {
	const full = fullHex(hex);
	const [r, g, b] = [1, 3, 5].map((i) => {
		const c = parseInt(full.slice(i, i + 2), 16) / 255;
		return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
	return (hi + 0.05) / (lo + 0.05);
}

/** The tokens the editor shows. accent-text only colours buttons of older palettes. */
export const EDITABLE = PALETTE_TOKENS.filter((t) => t !== 'accent-text');

const BUTTON_FALLBACK: Partial<Record<PaletteToken, PaletteToken>> = {
	button: 'accent',
	'button-text': 'accent-text'
};

/**
 * Whether this scheme's buttons follow its accent: it was saved before buttons
 * had their own tokens (sets an accent token, no button token). Mirrors
 * palette_css in core/src/css.rs.
 */
export function buttonsFollowAccent(colors: Palette[Scheme]): boolean {
	return (
		('accent' in colors || 'accent-text' in colors) && !('button' in colors || 'button-text' in colors)
	);
}

export function effective(palette: Palette, scheme: Scheme, token: PaletteToken): string {
	const colors = palette[scheme];
	const fallback = BUTTON_FALLBACK[token];
	if (fallback && buttonsFollowAccent(colors)) return effective(palette, scheme, fallback);
	return colors[token] ?? DEFAULTS[scheme][token];
}

/** Pairs below their minimum contrast, in both schemes. */
export function contrastWarnings(palette: Palette) {
	return (['light', 'dark'] as const).flatMap((scheme) =>
		PAIRS.map(([fg, bg, min]) => ({
			scheme,
			fg,
			bg,
			min,
			value: contrast(effective(palette, scheme, fg), effective(palette, scheme, bg))
		})).filter((w) => w.value < w.min)
	);
}
