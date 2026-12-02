<script lang="ts">
	// A member's own appearance: theme, colour scheme, and personal CSS. All of it
	// is stored on the account, so it follows them to other devices.
	import { onMount } from 'svelte';
	import { api, type AppearanceSettings } from '#lib/api.ts';
	import { brand } from '#lib/branding.svelte.ts';
	import { BUILTIN_THEME, previewLayer } from '#lib/sheets.ts';
	import Avatar from '#lib/Avatar.svelte';
	import Select from '#lib/components/Select.svelte';
	import { session, setAppearance, setAvatar } from '#lib/session.svelte.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';

	let settings = $state<AppearanceSettings | null>(null);
	let css = $state('');
	let cssShown = $state(false);
	let cssProblem = $state<string | null>(null);
	// Messages appear beside the control used (see feedback.svelte.ts).
	const feedback = new Feedback();

	const siteDefaultName = $derived(
		brand.info?.themes.find((t) => t.id === brand.info?.default_theme_id)?.name ?? 'Default'
	);
	const siteScheme = $derived(
		{ dark: 'dark', light: 'light', system: "your device's setting" }[brand.info?.default_scheme ?? 'dark']
	);
	// "" follows the site default; deleting a theme resets members who used it.
	const themeValue = $derived(settings?.theme_id == null ? '' : String(settings.theme_id));

	onMount(() => {
		api
			.appearance()
			.then((a) => {
				settings = a;
				css = a.custom_css;
			})
			.catch((e) => feedback.show('error', (e as Error).message, 'top'));
		return () => previewLayer('user', null);
	});

	async function save(patch: Parameters<typeof api.updateAppearance>[0], message: string) {
		let a: AppearanceSettings | null = null;
		await feedback.run(async () => {
			a = await api.updateAppearance(patch);
			settings = a;
			setAppearance({ theme_id: a.theme_id, color_scheme: a.color_scheme, css_url: a.css_url });
		}, message);
		return a as AppearanceSettings | null;
	}

	function setTheme(value: string) {
		save({ theme_id: value ? Number(value) : null }, 'Theme saved.');
	}

	function setScheme(value: '' | 'dark' | 'light') {
		save({ color_scheme: value || null }, 'Colour scheme saved.');
	}

	async function previewCss() {
		try {
			await api.checkCss(css);
			cssProblem = null;
			previewLayer('user', css);
			cssShown = true;
		} catch (e) {
			cssProblem = (e as Error).message;
		}
	}

	async function saveCss(event: SubmitEvent) {
		event.preventDefault();
		const a = await save({ custom_css: css }, css.trim() ? 'Personal CSS saved.' : 'Personal CSS removed.');
		if (a) {
			css = a.custom_css;
			cssProblem = null;
			previewLayer('user', null);
			cssShown = false;
		} else {
			// Shown under the textarea instead, with aria-invalid.
			cssProblem = feedback.error;
			feedback.clear();
		}
	}

	async function uploadAvatar(event: Event) {
		const input = event.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		if (!file) return;
		await feedback.run(async () => setAvatar((await api.uploadAvatar(file)).avatar_url), 'Avatar updated.');
		input.value = '';
	}

	function removeAvatar() {
		feedback.run(async () => {
			await api.removeAvatar();
			setAvatar(null);
		}, 'Avatar removed.');
	}

	function discardCss() {
		css = settings?.custom_css ?? '';
		cssProblem = null;
		previewLayer('user', null);
		cssShown = false;
	}
</script>

<svelte:head><title>Account · {brand.info?.site_name ?? 'Claims'}</title></svelte:head>

<main {@attach feedback.track}>
	<h1>Account</h1>
	<p class="muted">Signed in as {session.info?.user?.username}. These choices are saved to your account.</p>
	<FeedbackLine {feedback} at="top" />

	{#if !settings || !brand.info}
		<p class="muted">Loading…</p>
	{:else}
		<section class="card stack" aria-labelledby="avatar-heading" data-feedback="avatar">
			<h2 id="avatar-heading">Avatar</h2>
			<div class="avatar-row">
				<Avatar url={session.info?.user?.avatar_url} name={session.info?.user?.username ?? '?'} size={72} />
				<div class="field">
					<label for="avatar-file">Upload an image</label>
					<input id="avatar-file" type="file" accept="image/png,image/jpeg,image/webp,image/gif"
						aria-describedby="avatar-hint" onchange={uploadAvatar} />
					<small id="avatar-hint" class="muted">PNG, JPEG, WebP, or GIF (animated is fine), up to 2 MB. Square works
						best; it is shown as a circle next to your name.</small>
					{#if session.info?.user?.avatar_url}
						<div><button type="button" class="secondary small" onclick={removeAvatar}>Remove avatar</button></div>
					{/if}
					<FeedbackLine {feedback} at="avatar" />
				</div>
			</div>
		</section>

		<section class="card stack" aria-labelledby="appearance-heading" data-feedback="appearance">
			<h2 id="appearance-heading">Appearance</h2>
			<div class="row">
				<div class="field">
					<label for="theme">Theme</label>
					<Select id="theme" value={themeValue} onchange={setTheme} options={[
						{ value: '', label: `Site default (${siteDefaultName})` },
						...brand.info.themes.map((t) => ({ value: String(t.id ?? BUILTIN_THEME), label: t.name }))
					]} />
				</div>
				<div class="field">
					<label for="scheme">Colour scheme</label>
					<Select id="scheme" value={settings.color_scheme ?? ''} onchange={setScheme} aria-describedby="scheme-hint"
						options={[
							{ value: '', label: `Site default (${siteScheme})` },
							{ value: 'dark', label: 'Dark' },
							{ value: 'light', label: 'Light' }
						]} />
					<small id="scheme-hint" class="muted">The sun and moon button in the header changes this too.</small>
				</div>
			</div>
			<FeedbackLine {feedback} at="appearance" />
		</section>

		<section class="card stack" aria-labelledby="css-heading" data-feedback="css">
			<h2 id="css-heading">Personal CSS</h2>
			{#if !settings.personal_css}
				<p class="muted">Personal CSS is turned off on this site.</p>
				{#if settings.custom_css}
					<p class="muted">Your saved CSS is kept but not applied. You can remove it:</p>
					<div><button type="button" class="secondary" onclick={() => save({ custom_css: '' }, 'Personal CSS removed.')}
						>Remove my CSS</button></div>
				{/if}
			{:else}
				<form class="stack" onsubmit={saveCss}>
					<div class="field">
						<label for="custom-css">CSS only you see</label>
						<textarea id="custom-css" class="code" bind:value={css} spellcheck="false" autocapitalize="off"
							autocomplete="off" aria-describedby="custom-css-hint" aria-invalid={cssProblem ? 'true' : undefined}
						></textarea>
						<small id="custom-css-hint" class="muted">Applied last, after the site's CSS and your theme. Up to 100 KB.
							No <code>@import</code>; <code>url()</code> only to files the site's managers uploaded. Class names
							other than the documented ones may change between versions.</small>
						{#if cssProblem}<p class="error" role="alert">{cssProblem}</p>{/if}
					</div>
					<div class="actions">
						<button type="submit">Save CSS</button>
						<button type="button" class="secondary" onclick={previewCss}>Preview</button>
						{#if cssShown}<button type="button" class="secondary" onclick={discardCss}>Discard changes</button>{/if}
					</div>
				</form>
			{/if}
			<FeedbackLine {feedback} at="css" />
		</section>
	{/if}
</main>

<style>
	main {
		--page-width: 48rem;
		display: grid;
		gap: var(--space-5);
		align-content: start;
	}
	h1,
	p {
		margin: 0;
	}
	h2 {
		margin: 0;
		font-size: var(--text-lg);
	}
	.avatar-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-5);
	}
	.avatar-row .field {
		flex: 1 1 16rem;
	}
	button.small {
		padding: 0.15rem 0.6rem;
		font-size: var(--text-sm);
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-4);
	}
	.row .field {
		flex: 1 1 14rem;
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
</style>
