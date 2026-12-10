<script lang="ts">
	// Manager theming: the theme list and editor, the default theme, site CSS,
	// personal CSS on or off, and the files CSS may use. Edits preview in this
	// browser only (lib/sheets.ts); saving publishes them. CSS is previewed only
	// after the server's check accepts it, so a preview never loads other sites.
	import { onMount } from 'svelte';
	import { api, type Palette, type Seasonal, type Theming } from './api.ts';
	import { applyBranding, brand, loadBranding } from './branding.svelte.ts';
	import PaletteEditor from './PaletteEditor.svelte';
	import { emptyPalette } from './palette.ts';
	import { previewLayer, previewTheme } from './sheets.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import FileButton from '#lib/components/FileButton.svelte';
	import Select from '#lib/components/Select.svelte';

	interface Draft {
		/** null: the built-in theme, whose palette is the branding palette and which has no CSS. */
		id: number | null;
		name: string;
		palette: Palette;
		css: string;
		/** The last CSS the server accepted; this is what the preview shows. */
		shownCss: string;
	}

	let theming = $state<Theming | null>(null);
	let draft = $state<Draft | null>(null);
	let confirmingDelete = $state(false);
	let newName = $state('');
	let siteCss = $state('');
	let siteCssShown = $state(false);
	const feedback = new Feedback();
	let cssProblem = $state<string | null>(null);
	let siteCssProblem = $state<string | null>(null);

	onMount(() => {
		load().catch((e) => feedback.show('error', (e as Error).message, 'top'));
		// Leaving the page drops unsaved previews.
		return () => {
			previewTheme(null);
			previewLayer('site', null);
		};
	});

	async function load() {
		theming = await api.theming();
		siteCss = theming.site_css;
	}

	// Messages appear beside the control used (see feedback.svelte.ts).
	const run = (fn: () => Promise<unknown>, message: string, at?: string) => feedback.run(fn, message, at);

	function showDraft() {
		if (draft) previewTheme({ palette: $state.snapshot(draft.palette) as Palette, css: draft.shownCss });
	}

	function edit(id: number | null) {
		const theme = theming?.themes.find((t) => t.id === id);
		const palette = id === null ? brand.info?.palette : theme?.palette;
		draft = {
			id,
			name: theme?.name ?? 'Default',
			palette: structuredClone($state.snapshot(palette)) ?? emptyPalette(),
			css: theme?.css ?? '',
			shownCss: theme?.css ?? ''
		};
		confirmingDelete = false;
		cssProblem = null;
		showDraft();
	}

	function closeEditor() {
		draft = null;
		previewTheme(null);
	}

	/** Resolves to an error message, or null when the server accepts the CSS. */
	async function problemWith(css: string): Promise<string | null> {
		try {
			await api.checkCss(css);
			return null;
		} catch (e) {
			return (e as Error).message;
		}
	}

	async function previewDraftCss() {
		if (!draft) return;
		const css = draft.css;
		cssProblem = await problemWith(css);
		if (!cssProblem && draft) {
			draft.shownCss = css;
			showDraft();
		}
	}

	function saveDraft(event: SubmitEvent) {
		event.preventDefault();
		const d = draft;
		if (!d) return;
		run(async () => {
			const palette = $state.snapshot(d.palette) as Palette;
			if (d.id === null) {
				applyBranding(await api.updateBranding({ palette }));
			} else {
				const theme = await api.updateTheme(d.id, { name: d.name.trim(), palette, css: d.css });
				d.name = theme.name;
				d.shownCss = theme.css;
				showDraft();
				await Promise.all([load(), loadBranding()]);
			}
			cssProblem = null;
		}, `Theme “${d.name.trim()}” saved.`);
	}

	function createTheme(event: SubmitEvent) {
		event.preventDefault();
		run(async () => {
			const theme = await api.createTheme({ name: newName.trim() });
			newName = '';
			await Promise.all([load(), loadBranding()]);
			edit(theme.id);
		}, 'Theme added. Pick its colours below, then save.');
	}

	function deleteTheme() {
		const d = draft;
		if (!d || d.id === null) return;
		run(async () => {
			await api.deleteTheme(d.id!);
			closeEditor();
			await Promise.all([load(), loadBranding()]);
		}, `Theme “${d.name}” deleted. Members who used it now see the default theme.`, 'themes');
	}

	function setDefault(value: string) {
		run(async () => {
			theming = await api.updateTheming({ default_theme_id: value ? Number(value) : null });
			await loadBranding();
		}, 'Default theme saved.');
	}

	const SEASONAL_SAVED: Record<Seasonal, string> = {
		off: 'Seasonal effects are off.',
		snow: 'It snows for everyone who hasn’t turned it off.',
		auto: 'It snows from December 1 to January 1.'
	};

	function setSeasonal(value: string) {
		const seasonal = value as Seasonal;
		run(async () => {
			theming = await api.updateTheming({ seasonal });
			await loadBranding();
		}, SEASONAL_SAVED[seasonal], 'seasonal');
	}

	async function previewSiteCss() {
		siteCssProblem = await problemWith(siteCss);
		if (!siteCssProblem) {
			previewLayer('site', siteCss);
			siteCssShown = true;
		}
	}

	function saveSiteCss(event: SubmitEvent) {
		event.preventDefault();
		run(async () => {
			theming = await api.updateTheming({ site_css: siteCss });
			siteCss = theming.site_css;
			siteCssProblem = null;
			await loadBranding();
			previewLayer('site', null);
			siteCssShown = false;
		}, 'Site CSS saved.');
	}

	function discardSiteCss() {
		siteCss = theming?.site_css ?? '';
		siteCssProblem = null;
		previewLayer('site', null);
		siteCssShown = false;
	}

	function setPersonalCss(event: Event) {
		const on = (event.currentTarget as HTMLInputElement).checked;
		run(async () => {
			theming = await api.updateTheming({ personal_css: on });
			await loadBranding();
		}, on ? 'Members can add personal CSS.' : 'Personal CSS is off for everyone.');
	}

	function uploadAsset(file: File) {
		run(async () => {
			await api.uploadAsset(file);
			await load();
		}, `Uploaded ${file.name}.`);
	}

	function deleteAsset(file: string, label: string) {
		run(async () => {
			await api.deleteAsset(file);
			await load();
		}, `Deleted ${label}. CSS that still uses it will no longer find it.`);
	}

	function copyUrl(url: string) {
		run(() => navigator.clipboard.writeText(`url(${url})`), `Copied url(${url}).`);
	}

	function size(bytes: number) {
		return bytes < 1024 ? `${bytes} B` : `${Math.round(bytes / 1024)} KB`;
	}
</script>

<section class="card stack" aria-labelledby="themes-heading" {@attach feedback.track}>
	<h2 id="themes-heading">Themes and CSS</h2>
	<FeedbackLine {feedback} at="top" />

	{#if !theming}
		<p class="muted">Loading…</p>
	{:else}
		<div class="field" data-feedback="default">
			<label for="default-theme">Default theme</label>
			<Select id="default-theme" value={theming.default_theme_id === null ? '' : String(theming.default_theme_id)}
				onchange={setDefault} aria-describedby="default-theme-hint" options={[
					{ value: '', label: 'Default (built-in)' },
					...theming.themes.map((t) => ({ value: String(t.id), label: t.name }))
				]} />
			<small id="default-theme-hint" class="muted">What visitors and members see until they pick another theme.</small>
			<FeedbackLine {feedback} at="default" />
		</div>

		<div class="field" data-feedback="seasonal">
			<label for="seasonal">Seasonal effects</label>
			<Select id="seasonal" value={theming.seasonal} onchange={setSeasonal} aria-describedby="seasonal-hint" options={[
				{ value: 'off', label: 'Off' },
				{ value: 'auto', label: 'Snow from December 1 to January 1' },
				{ value: 'snow', label: 'Snow now' }
			]} />
			<small id="seasonal-hint" class="muted">
				Falling snow over every page, the sign-in page included. Members can turn it off on their Account page;
				it never shows to people who ask their device for reduced motion.
			</small>
			<FeedbackLine {feedback} at="seasonal" />
		</div>

		<div class="stack" data-feedback="themes">
		<ul class="themes" aria-label="Themes">
			<li>
				<span>Default <span class="muted">(built-in)</span></span>
				<button type="button" class="secondary small" onclick={() => edit(null)}
					aria-pressed={draft?.id === null}>Edit colours</button>
			</li>
			{#each theming.themes as theme (theme.id)}
				<li>
					<span>{theme.name}</span>
					<button type="button" class="secondary small" onclick={() => edit(theme.id)}
						aria-pressed={draft?.id === theme.id}>Edit</button>
				</li>
			{/each}
		</ul>

		<form class="add" onsubmit={createTheme}>
			<label for="new-theme">New theme</label>
			<input id="new-theme" bind:value={newName} maxlength="64" required placeholder="Name" autocomplete="off" />
			<button type="submit" class="secondary">Add theme</button>
		</form>
		<FeedbackLine {feedback} at="themes" />
		</div>

		{#if draft}
			<form class="editor stack" onsubmit={saveDraft} aria-labelledby="editor-heading" data-feedback="editor">
				<h3 id="editor-heading">Editing “{draft.name}”</h3>
				<p class="muted">
					You are previewing this theme. Only you see it until you save.
					{#if draft.id === null}Its colours apply to everyone using the built-in theme. For CSS that applies to every
						theme, use Site CSS below.{/if}
				</p>
				{#if draft.id !== null}
					<div class="field">
						<label for="theme-name">Name</label>
						<input id="theme-name" bind:value={draft.name} maxlength="64" required autocomplete="off" />
					</div>
				{/if}

				<PaletteEditor bind:palette={draft.palette} onchange={showDraft} />

				{#if draft.id !== null}
					<div class="field">
						<label for="theme-css">Theme CSS</label>
						<textarea id="theme-css" class="code" bind:value={draft.css} spellcheck="false" autocapitalize="off"
							autocomplete="off" aria-describedby="theme-css-hint" aria-invalid={cssProblem ? 'true' : undefined}
						></textarea>
						<small id="theme-css-hint" class="muted">Applied after the site CSS for members using this theme. Up to 100
							KB. No <code>@import</code>; <code>url()</code> only to files uploaded below. See
							<code>docs/operating/theming.md</code> for the tokens and class names that stay stable.</small>
						{#if cssProblem}<p class="error" role="alert">{cssProblem}</p>{/if}
						<div><button type="button" class="secondary small" onclick={previewDraftCss}>Preview CSS</button></div>
					</div>
				{/if}

				<div class="actions">
					<button type="submit">Save theme</button>
					<button type="button" class="secondary" onclick={closeEditor}>Close without saving</button>
					{#if draft.id !== null}
						{#if confirmingDelete}
							<button type="button" class="danger" onclick={deleteTheme}>Delete “{draft.name}” for everyone</button>
							<button type="button" class="secondary" onclick={() => (confirmingDelete = false)}>Keep it</button>
						{:else}
							<button type="button" class="secondary" onclick={() => (confirmingDelete = true)}>Delete theme…</button>
						{/if}
					{/if}
				</div>
				<FeedbackLine {feedback} at="editor" />
			</form>
		{/if}

		<form class="stack" onsubmit={saveSiteCss} data-feedback="site-css">
			<div class="field">
				<label for="site-css">Site CSS</label>
				<textarea id="site-css" class="code" bind:value={siteCss} spellcheck="false" autocapitalize="off"
					autocomplete="off" aria-describedby="site-css-hint" aria-invalid={siteCssProblem ? 'true' : undefined}
				></textarea>
				<small id="site-css-hint" class="muted">Applies to everyone, under every theme (themes and personal CSS can
					override it). Same limits as theme CSS.</small>
				{#if siteCssProblem}<p class="error" role="alert">{siteCssProblem}</p>{/if}
			</div>
			<div class="actions">
				<button type="submit">Save site CSS</button>
				<button type="button" class="secondary" onclick={previewSiteCss}>Preview</button>
				{#if siteCssShown}<button type="button" class="secondary" onclick={discardSiteCss}>Discard changes</button>{/if}
			</div>
			<FeedbackLine {feedback} at="site-css" />
		</form>

		<div data-feedback="personal">
			<label class="check">
				<input type="checkbox" checked={theming.personal_css} onchange={setPersonalCss} />
				Let members add personal CSS (only they see it)
			</label>
			<FeedbackLine {feedback} at="personal" />
		</div>

		<div class="stack" data-feedback="files">
			<h3>Files for CSS</h3>
			<p class="muted">
				Fonts (WOFF2, WOFF) and images, up to 1 MB each. Use a file's address in <code>url()</code>, for example in
				<code>@font-face</code>.
			</p>
			{#if theming.assets.length}
				<ul class="assets">
					{#each theming.assets as asset (asset.file)}
						<li>
							<span class="label">{asset.label}</span>
							<code>{asset.url}</code>
							<span class="muted">{size(asset.bytes)}</span>
							<button type="button" class="secondary small" onclick={() => copyUrl(asset.url)}>Copy url()</button>
							<button type="button" class="secondary small" onclick={() => deleteAsset(asset.file, asset.label)}
								>Delete</button>
						</li>
					{/each}
				</ul>
			{/if}
			<div class="field">
				<label id="asset-label" for="asset-file">Upload a file</label>
				<FileButton id="asset-file" labelledby="asset-label" accept=".woff2,.woff,font/woff2,font/woff,image/*"
					onfile={uploadAsset} />
			</div>
			<FeedbackLine {feedback} at="files" />
		</div>
	{/if}
</section>

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		.themes,
		.assets {
			list-style: none;
			margin: 0;
			padding: 0;
			display: grid;
			gap: var(--space-1);
		}
		.themes li,
		.assets li {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-3);
			padding: var(--space-2) var(--space-3);
			background: var(--row);
			border-radius: var(--radius-sm);
		}
		.themes li > span:first-child,
		.assets .label {
			flex: 1;
			min-inline-size: 8rem;
		}
		.themes [aria-pressed='true'] {
			border-color: var(--accent);
		}
		.add {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-2);
		}
		.editor {
			border: 1px solid var(--accent);
			border-radius: var(--radius-md);
			padding: var(--space-4);
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-2);
		}
		textarea.code {
			font-family: var(--font-mono);
			font-size: var(--text-sm);
			inline-size: 100%;
			/* Grows with its content between these limits where field-sizing is supported. */
			field-sizing: content;
			block-size: auto;
			min-block-size: 6lh;
			max-block-size: 24lh;
			tab-size: 2;
		}
		.check {
			display: flex;
			align-items: center;
			gap: var(--space-2);
		}
		button.small {
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
		}
		button.danger {
			background: var(--danger);
			border-color: var(--danger);
			color: var(--bg);
		}
	}
</style>
