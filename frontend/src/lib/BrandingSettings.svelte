<script lang="ts">
	// Manager branding editor: site name, logo, favicon, and the default scheme.
	// Colours and CSS live in ThemeSettings.svelte.
	import { api, type Branding } from './api.ts';
	import { applyBranding, brand } from './branding.svelte.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import FileButton from '#lib/components/FileButton.svelte';
	import { Image, Pencil, Plus } from '@lucide/svelte';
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

	function removeImage(kind: 'logo' | 'favicon', label: string) {
		feedback.run(async () => applyBranding(await api.deleteBrandingImage(kind)), `${label} removed.`, kind);
	}
</script>

<section class="card stack" aria-labelledby="branding-heading" {@attach feedback.track}>
	<h2 id="branding-heading">Branding</h2>
	<FeedbackLine {feedback} at="top" />

	<div class="images">
		{#each [
			{ kind: 'logo', label: 'Logo', url: brand.info?.logo_url,
				accept: 'image/png,image/jpeg,image/webp,image/gif,image/svg+xml',
				hint: 'PNG, JPEG, WebP, GIF, or SVG, up to 512 KB. Shown in the header.' },
			{ kind: 'favicon', label: 'Favicon', url: brand.info?.favicon_url,
				accept: 'image/png,image/x-icon,image/vnd.microsoft.icon,image/svg+xml,.ico',
				hint: 'PNG, ICO, or SVG, up to 128 KB. Square works best.' }
		] as const as { kind, label, url, accept, hint } (kind)}
			{@const action = url ? `Change ${kind}` : `Add ${kind}`}
			<div class="field image" data-feedback={kind}>
				<label for={`${kind}-file`}>{label}</label>
				<div class="image-preview" class:favicon={kind === 'favicon'}>
					<div class="image-frame">
						{#if url}
							<img src={url} alt={`Current ${kind}`} />
						{:else}
							<span role="img" aria-label={`No ${kind} uploaded`}><Image size={kind === 'logo' ? 34 : 24} aria-hidden="true" /></span>
						{/if}
					</div>
					<FileButton id={`${kind}-file`} class="image-edit" label={action} title={action}
						{accept} aria-describedby={`${kind}-hint`} onfile={(file) => upload(kind, file)}>
						{#if url}
							<Pencil size={18} aria-hidden="true" />
						{:else}
							<Plus size={20} aria-hidden="true" />
						{/if}
					</FileButton>
				</div>
				<small id={`${kind}-hint`} class="muted">{hint}</small>
				{#if url}
					<button type="button" class="secondary small" onclick={() => removeImage(kind, label)}>Remove {kind}</button>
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
			align-items: flex-start;
			gap: 1.5rem;
		}
		.image {
			display: grid;
			gap: 0.35rem;
			max-inline-size: 22rem;
		}
		.image-preview {
			position: relative;
			inline-size: 8rem;
			margin-block: 0.25rem;
		}
		.image-frame {
			display: grid;
			place-items: center;
			grid-template: minmax(0, 1fr) / minmax(0, 1fr);
			aspect-ratio: 1;
			border: 2px solid var(--accent);
			border-radius: 1.25rem;
			color: var(--accent);
		}
		.image-frame img {
			inline-size: 100%;
			block-size: 100%;
			min-block-size: 0;
			padding: 0.45rem;
			border-radius: inherit;
			object-fit: contain;
		}
		.image-preview :global(.image-edit) {
			position: absolute;
			inset-inline-end: -0.25rem;
			inset-block-end: -0.25rem;
			display: grid;
			place-items: center;
			inline-size: 2.25rem;
			block-size: 2.25rem;
			padding: 0;
		}
		.image-preview.favicon {
			inline-size: 4.5rem;
		}
		button.small {
			justify-self: start;
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
		}
	}
</style>
