<script lang="ts">
	// Manager branding editor: site name, logo, favicon, and the default scheme.
	// Colours and CSS live in ThemeSettings.svelte.
	import { api, type Branding } from './api.ts';
	import { applyBranding, brand } from './branding.svelte.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import FileButton from '#lib/components/FileButton.svelte';
	import Select from '#lib/components/Select.svelte';

	const SCHEMES: [Branding['default_scheme'], string][] = [
		['dark', 'Dark'],
		['light', 'Light'],
		['system', "Follow the visitor's device"]
	];

	let siteName = $state(brand.info?.site_name ?? '');
	let defaultScheme = $state<Branding['default_scheme']>(brand.info?.default_scheme ?? 'dark');
	// Messages appear beside the control used (see feedback.svelte.ts).
	const feedback = new Feedback();
	const run = (fn: () => Promise<unknown>, message: string) => feedback.run(fn, message);

	function saveText(event: SubmitEvent) {
		event.preventDefault();
		run(async () => {
			const b = await api.updateBranding({
				site_name: siteName.trim() || null,
				default_scheme: defaultScheme
			});
			applyBranding(b);
			siteName = b.site_name;
		}, 'Branding saved.');
	}

	function upload(kind: 'logo' | 'favicon', file: File) {
		run(async () => applyBranding(await api.uploadBrandingImage(kind, file)), kind === 'logo' ? 'Logo updated.' : 'Favicon updated.');
	}

	function removeImage(kind: 'logo' | 'favicon') {
		run(async () => applyBranding(await api.deleteBrandingImage(kind)), `${kind === 'logo' ? 'Logo' : 'Favicon'} removed.`);
	}
</script>

<section class="card stack" aria-labelledby="branding-heading" {@attach feedback.track}>
	<h2 id="branding-heading">Branding</h2>
	<FeedbackLine {feedback} at="top" />

	<div class="images">
		{#each [['logo', 'Logo', 'PNG, JPEG, WebP, GIF, or SVG, up to 512 KB. Shown in the header.'], ['favicon', 'Favicon', 'PNG, ICO, or SVG, up to 128 KB. Square works best.']] as const as [kind, label, hint] (kind)}
			{@const url = kind === 'logo' ? brand.info?.logo_url : brand.info?.favicon_url}
			<div class="field image" data-feedback={kind}>
				<label id={`${kind}-label`} for={`${kind}-file`}>{label}</label>
				<div class="preview">
					{#if url}<img src={url} alt={`Current ${label.toLowerCase()}`} />{:else}<span class="muted">None</span>{/if}
				</div>
				<FileButton id={`${kind}-file`} labelledby={`${kind}-label`} label={`Choose ${label.toLowerCase()}…`}
					accept="image/png,image/jpeg,image/webp,image/gif,image/x-icon,image/svg+xml,.ico"
					aria-describedby={`${kind}-hint`} onfile={(file) => upload(kind, file)} />
				<small id={`${kind}-hint`} class="muted">{hint}</small>
				{#if url}
					<button type="button" class="secondary small" onclick={() => removeImage(kind)}>Remove {label.toLowerCase()}</button>
				{/if}
				<FeedbackLine {feedback} at={kind} />
			</div>
		{/each}
	</div>

	<form class="stack" onsubmit={saveText} data-feedback="text">
		<div class="field">
			<label for="site-name">Site name</label>
			<input id="site-name" bind:value={siteName} maxlength="100" placeholder="Defaults to the group name"
				autocomplete="off" />
		</div>

		<div class="field">
			<label for="default-scheme">Default colour scheme</label>
			<Select id="default-scheme" bind:value={defaultScheme} aria-describedby="default-scheme-hint"
				options={SCHEMES.map(([value, label]) => ({ value, label }))} />
			<small id="default-scheme-hint" class="muted"
				>What members see until they switch it themselves with the button in the header.</small
			>
		</div>

		<div><button type="submit">Save branding</button></div>
		<FeedbackLine {feedback} at="text" />
	</form>
</section>

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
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
		button.small {
			justify-self: start;
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
		}
	}
</style>
