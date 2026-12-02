<script lang="ts">
	// Manager branding editor: site name, logo, favicon, and palette overrides.
	import { api, PALETTE_TOKENS, type Branding, type Palette, type PaletteToken } from './api.ts';
	import { applyBranding, brand, paintPalette } from './branding.svelte.ts';

	// Mirrors the -light/-dark defaults in src/app.css (used for previews and contrast).
	const DEFAULTS: Record<'light' | 'dark', Record<PaletteToken, string>> = {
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
	const LABELS: Record<PaletteToken, string> = {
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
	// [foreground, background, minimum ratio] pairs checked against WCAG 1.4.3.
	const PAIRS: [PaletteToken, PaletteToken, number][] = [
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
	const SCHEMES: [Branding['default_scheme'], string][] = [
		['dark', 'Dark'],
		['light', 'Light'],
		['system', "Follow the visitor's device"]
	];

	let siteName = $state(brand.info?.site_name ?? '');
	let palette = $state<Palette>(structuredClone($state.snapshot(brand.info?.palette)) ?? { light: {}, dark: {} });
	let defaultScheme = $state<Branding['default_scheme']>(brand.info?.default_scheme ?? 'dark');
	let error = $state<string | null>(null);
	let saved = $state<string | null>(null);

	function effective(scheme: 'light' | 'dark', token: PaletteToken) {
		return palette[scheme][token] ?? DEFAULTS[scheme][token];
	}

	function luminance(hex: string) {
		const full = hex.length === 4 ? `#${[...hex.slice(1)].map((c) => c + c).join('')}` : hex;
		const [r, g, b] = [1, 3, 5].map((i) => {
			const c = parseInt(full.slice(i, i + 2), 16) / 255;
			return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
		});
		return 0.2126 * r + 0.7152 * g + 0.0722 * b;
	}

	function ratio(a: string, b: string) {
		const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
		return (hi + 0.05) / (lo + 0.05);
	}

	const warnings = $derived(
		(['light', 'dark'] as const).flatMap((scheme) =>
			PAIRS.map(([fg, bg, min]) => ({
					scheme,
					fg,
					bg,
					min,
					value: ratio(effective(scheme, fg), effective(scheme, bg))
				}))
				.filter((w) => w.value < w.min)
		)
	);

	// Leaving the page drops an unsaved preview.
	$effect(() => () => {
		if (brand.info) paintPalette(brand.info.palette);
	});

	async function run(fn: () => Promise<void>, message: string) {
		error = null;
		saved = null;
		try {
			await fn();
			saved = message;
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function saveText(event: SubmitEvent) {
		event.preventDefault();
		run(async () => {
			const b = await api.updateBranding({
				site_name: siteName.trim() || null,
				palette,
				default_scheme: defaultScheme
			});
			applyBranding(b);
			siteName = b.site_name;
		}, 'Branding saved.');
	}

	function setColor(scheme: 'light' | 'dark', token: PaletteToken, value: string) {
		palette[scheme][token] = value;
		// Live preview; Save stores it.
		paintPalette($state.snapshot(palette) as Palette);
	}

	function resetColor(scheme: 'light' | 'dark', token: PaletteToken) {
		delete palette[scheme][token];
		paintPalette($state.snapshot(palette) as Palette);
	}

	function upload(kind: 'logo' | 'favicon', event: Event) {
		const input = event.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		if (!file) return;
		run(async () => {
			applyBranding(await api.uploadBrandingImage(kind, file));
			input.value = '';
		}, kind === 'logo' ? 'Logo updated.' : 'Favicon updated.');
	}

	function removeImage(kind: 'logo' | 'favicon') {
		run(async () => applyBranding(await api.deleteBrandingImage(kind)), `${kind === 'logo' ? 'Logo' : 'Favicon'} removed.`);
	}
</script>

<section class="card stack" aria-labelledby="branding-heading">
	<h2 id="branding-heading">Branding</h2>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if saved}<p class="ok" role="status">{saved}</p>{/if}

	<div class="images">
		{#each [['logo', 'Logo', 'PNG, JPEG, WebP, GIF, or SVG, up to 512 KB. Shown in the header.'], ['favicon', 'Favicon', 'PNG, ICO, or SVG, up to 128 KB. Square works best.']] as const as [kind, label, hint] (kind)}
			{@const url = kind === 'logo' ? brand.info?.logo_url : brand.info?.favicon_url}
			<div class="field image">
				<label for={`${kind}-file`}>{label}</label>
				<div class="preview">
					{#if url}<img src={url} alt={`Current ${label.toLowerCase()}`} />{:else}<span class="muted">None</span>{/if}
				</div>
				<input id={`${kind}-file`} type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/x-icon,image/svg+xml,.ico"
					aria-describedby={`${kind}-hint`} onchange={(e) => upload(kind, e)} />
				<small id={`${kind}-hint`} class="muted">{hint}</small>
				{#if url}
					<button type="button" class="secondary small" onclick={() => removeImage(kind)}>Remove {label.toLowerCase()}</button>
				{/if}
			</div>
		{/each}
	</div>

	<form class="stack" onsubmit={saveText}>
		<div class="field">
			<label for="site-name">Site name</label>
			<input id="site-name" bind:value={siteName} maxlength="100" placeholder="Defaults to the group name"
				autocomplete="off" />
		</div>

		<div class="field">
			<label for="default-scheme">Default colour scheme</label>
			<select id="default-scheme" bind:value={defaultScheme} aria-describedby="default-scheme-hint">
				{#each SCHEMES as [value, label] (value)}<option {value}>{label}</option>{/each}
			</select>
			<small id="default-scheme-hint" class="muted"
				>What members see until they switch it themselves with the button in the header.</small
			>
		</div>

		<fieldset>
			<legend>Colours</legend>
			<p class="muted">Changes preview immediately. Save to keep them. Reset returns a colour to the default.</p>
			<div class="palette" role="table" aria-label="Palette">
				<div role="row" class="head">
					<span role="columnheader">Token</span><span role="columnheader">Light</span><span role="columnheader">Dark</span>
				</div>
				{#each PALETTE_TOKENS as token (token)}
					<div role="row">
						<span role="rowheader">{LABELS[token]}</span>
						{#each ['light', 'dark'] as const as scheme (scheme)}
							<span role="cell" class="swatch">
								<input type="color" value={effective(scheme, token).length === 4
									? `#${[...effective(scheme, token).slice(1)].map((c) => c + c).join('')}`
									: effective(scheme, token)}
									aria-label={`${LABELS[token]}, ${scheme} scheme`}
									oninput={(e) => setColor(scheme, token, e.currentTarget.value)} />
								{#if palette[scheme][token]}
									<button type="button" class="link" onclick={() => resetColor(scheme, token)}
										aria-label={`Reset ${LABELS[token]}, ${scheme} scheme`}>Reset</button>
								{/if}
							</span>
						{/each}
					</div>
				{/each}
			</div>
		</fieldset>

		{#if warnings.length}
			<div class="warning" role="status">
				<p><strong>Low contrast</strong> (text needs at least 4.5:1):</p>
				<ul>
					{#each warnings as w (`${w.scheme}${w.fg}${w.bg}`)}
						<li>{w.scheme}: {LABELS[w.fg]} on {LABELS[w.bg]} is {w.value.toFixed(2)}:1</li>
					{/each}
				</ul>
			</div>
		{/if}

		<div><button type="submit">Save branding</button></div>
	</form>
</section>

<style>
	h2 {
		margin: 0;
		font-size: var(--text-lg);
	}
	fieldset {
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 0.75rem 1rem;
	}
	.images {
		display: flex;
		flex-wrap: wrap;
		gap: 1.5rem;
	}
	.image {
		display: grid;
		gap: 0.35rem;
		max-inline-size: 22rem;
	}
	.preview {
		block-size: 48px;
		display: flex;
		align-items: center;
	}
	.preview img {
		max-block-size: 48px;
		max-inline-size: 12rem;
		object-fit: contain;
	}
	.palette {
		display: grid;
		gap: 0.3rem;
	}
	.palette [role='row'] {
		display: grid;
		grid-template-columns: minmax(10rem, 1fr) 8rem 8rem;
		align-items: center;
		gap: 0.75rem;
	}
	.palette .head {
		color: var(--muted);
		font-size: var(--text-sm);
	}
	.swatch {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}
	.swatch input[type='color'] {
		inline-size: 2.75rem;
		block-size: 2rem;
		padding: 0;
	}
	button.link {
		background: none;
		border: 0;
		padding: 0;
		color: var(--accent);
		text-decoration: underline;
		font-size: var(--text-sm);
	}
	button.small {
		justify-self: start;
		padding: 0.15rem 0.6rem;
		font-size: var(--text-sm);
	}
	.warning {
		border-left: 4px solid var(--danger);
		padding-left: 0.75rem;
	}
	.warning ul {
		margin: 0.25rem 0 0;
	}
	.ok {
		color: var(--accent);
	}
</style>
