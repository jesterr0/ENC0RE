// Built-in palette and its contrast rules. DEFAULTS mirrors the -light/-dark
// values in src/app.css; keep both in step with backend claims/branding.py (Token).

import type { Palette, PaletteToken } from './api.ts';

export type Scheme = 'light' | 'dark';

export const DEFAULTS: Record<Scheme, Record<PaletteToken, string>> = {
	light: {
		bg: '#f4f5f7',
		surface: '#ffffff',
		raised: '#ffffff',
		row: '#f5f6f8',
		input: '#ffffff',
		text: '#1d1f23',
		muted: '#545a66',
		subtle: '#646a77',
		border: '#d3d6dc',
		accent: '#3346c7',
		'accent-text': '#ffffff',
		danger: '#b3261e'
	},
	dark: {
		bg: '#141518',
		surface: '#1c1d21',
		raised: '#25272c',
		row: '#212327',
		input: '#17181b',
		text: '#e8e9ec',
		muted: '#b4b8c0',
		subtle: '#959aa3',
		border: '#383b42',
		accent: '#9aa8ff',
		'accent-text': '#10143a',
		danger: '#ffb4ab'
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
	accent: 'Accent (buttons, links)',
	'accent-text': 'Text on accent',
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
	['accent-text', 'accent', 4.5],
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

export function effective(palette: Palette, scheme: Scheme, token: PaletteToken): string {
	return palette[scheme][token] ?? DEFAULTS[scheme][token];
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
