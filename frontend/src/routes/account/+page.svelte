<script lang="ts">
	import { dateTime } from '#lib/format.ts';
	// A member's own appearance: theme, colour scheme, and personal CSS. All of it
	// is stored on the account, so it follows them to other devices. Also their
	// personal API tokens for the read API (/api/v1).
	import { onMount } from 'svelte';
	import { api, type ApiToken, type ApiTokenScope, type AppearanceSettings, type CreatedApiToken, type DateFormat } from '#lib/api.ts';
	import AccountCredentials from '#lib/AccountCredentials.svelte';
	import { brand } from '#lib/branding.svelte.ts';
	import { BUILTIN_THEME, previewLayer } from '#lib/sheets.ts';
	import LabelChip from '#lib/LabelChip.svelte';
	import { labelsFor } from '#lib/labels.svelte.ts';
	import ImageUploadPreview from '#lib/components/ImageUploadPreview.svelte';
	import Combobox from '#lib/components/Combobox.svelte';
	import Select from '#lib/components/Select.svelte';
	import { loadSession, session, setAppearance, setAvatar } from '#lib/session.svelte.ts';
	import TwoFactorSettings from '#lib/TwoFactorSettings.svelte';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';

	let settings = $state<AppearanceSettings | null>(null);
	let css = $state('');
	let timeZone = $state('');
	let dateFormat = $state<DateFormat | ''>('');
	let savingDateTime = $state(false);
	const deviceTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
	const supportedZones = Intl.supportedValuesOf?.('timeZone') ?? [];
	const timeZoneChoices = $derived(
		[...new Set(['UTC', deviceTimeZone, ...supportedZones, settings?.time_zone].filter(
			(zone): zone is string => !!zone
		))].sort()
	);
	const deviceTimeZoneLabel = `Use device settings (${deviceTimeZone})`;
	const dateFormatChoices: { value: DateFormat | ''; label: string }[] = [
		{ value: '', label: 'Browser default' },
		{ value: 'ymd', label: 'YYYY-MM-DD' },
		{ value: 'dmy', label: 'DD/MM/YYYY' },
		{ value: 'mdy', label: 'MM/DD/YYYY' }
	];
	const previewTimestamp = new Date().toISOString();
	let cssShown = $state(false);
	let cssProblem = $state<string | null>(null);
	let tokens = $state<ApiToken[] | null>(null);
	let tokenName = $state('');
	let tokenScope = $state<ApiTokenScope>('read');
	// The new token, shown once: the server keeps only its hash.
	let created = $state<CreatedApiToken | null>(null);
	let tokenPanel = $state<HTMLDivElement>();
	let copied = $state(false);
	const MAX_TOKENS = 5;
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
				timeZone = a.time_zone ?? '';
				dateFormat = a.date_format ?? '';
			})
			.catch((e) => feedback.show('error', (e as Error).message, 'top'));
		loadTokens();
		return () => previewLayer('user', null);
	});

	async function save(patch: Parameters<typeof api.updateAppearance>[0], message: string, at?: string) {
		let a: AppearanceSettings | null = null;
		await feedback.run(async () => {
			a = await api.updateAppearance(patch);
			settings = a;
			setAppearance({
				theme_id: a.theme_id,
				color_scheme: a.color_scheme,
				css_url: a.css_url,
				seasonal_effects: a.seasonal_effects,
				time_zone: a.time_zone,
				date_format: a.date_format
			});
		}, message, at);
		return a as AppearanceSettings | null;
	}

	const timeZoneChanged = $derived(timeZone !== (settings?.time_zone ?? ''));
	const dateFormatChanged = $derived(dateFormat !== (settings?.date_format ?? ''));

	async function saveDateTime(event: SubmitEvent) {
		event.preventDefault();
		if (savingDateTime || !(timeZoneChanged || dateFormatChanged)) return;
		const patch: Parameters<typeof api.updateAppearance>[0] = {};
		if (timeZoneChanged) patch.time_zone = timeZone || null;
		if (dateFormatChanged) patch.date_format = dateFormat || null;
		savingDateTime = true;
		try {
			const saved = await save(patch, 'Date and time preferences saved.', 'date-time');
			if (saved) {
				timeZone = saved.time_zone ?? '';
				dateFormat = saved.date_format ?? '';
			}
		} finally {
			savingDateTime = false;
		}
	}

	function setTheme(value: string) {
		save({ theme_id: value ? Number(value) : null }, 'Theme saved.');
	}

	function setSeasonal(event: Event) {
		const on = (event.currentTarget as HTMLInputElement).checked;
		save({ seasonal_effects: on }, on ? 'Seasonal effects are on.' : 'Seasonal effects are off for you.');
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

	function uploadAvatar(file: File) {
		feedback.run(async () => setAvatar((await api.uploadAvatar(file)).avatar_url), 'Avatar updated.');
	}

	function removeAvatar() {
		feedback.run(async () => {
			await api.removeAvatar();
			setAvatar(null);
		}, 'Avatar removed.');
	}

	async function loadTokens() {
		try {
			tokens = await api.apiTokens();
		} catch (e) {
			feedback.show('error', (e as Error).message, 'tokens');
		}
	}

	async function createToken(event: SubmitEvent) {
		event.preventDefault();
		await feedback.run(async () => {
			created = await api.createApiToken(tokenName.trim(), tokenScope);
			copied = false;
			tokenName = '';
			tokenScope = 'read';
		});
		await loadTokens();
	}

	async function revokeToken(token: ApiToken) {
		await feedback.run(async () => {
			await api.revokeApiToken(token.id);
			if (created?.id === token.id) created = null;
		}, `Token "${token.name}" revoked.`);
		await loadTokens();
	}

	async function copyToken() {
		if (!created) return;
		await navigator.clipboard.writeText(created.token);
		copied = true;
	}

	function when(value: string | null) {
		return value ? dateTime(value) : 'Never';
	}

	function discardCss() {
		css = settings?.custom_css ?? '';
		cssProblem = null;
		previewLayer('user', null);
		cssShown = false;
	}

	$effect(() => {
		if (created) tokenPanel?.scrollIntoView({ block: 'center' });
	});
</script>

<svelte:head><title>Account · {brand.info?.site_name ?? 'Enc0re'}</title></svelte:head>

<main {@attach feedback.track}>
	<h1>Account</h1>
	<p class="muted">Signed in as {session.info?.user?.username}. These choices are saved to your account.</p>
	{#if session.info?.user && labelsFor(session.info.user.username).length}
		<p class="my-labels" aria-label="Your labels">
			{#each labelsFor(session.info.user.username) as label (label.id)}<LabelChip {label} />{/each}
		</p>
	{/if}
	<FeedbackLine {feedback} at="top" />
	{#if session.info?.user}
		{#key session.info.user.id}
			<AccountCredentials username={session.info.user.username} />
		{/key}
	{/if}

	{#if !settings || !brand.info}
		<p class="muted">Loading…</p>
	{:else}
		<section class="card stack" aria-labelledby="avatar-heading" data-feedback="avatar">
			<h2 id="avatar-heading">Avatar</h2>
			<div class="field avatar-upload">
				<ImageUploadPreview kind="avatar" url={session.info?.user?.avatar_url} compact
					accept="image/png,image/jpeg,image/webp,image/gif" onfile={uploadAvatar} />
				<small id="avatar-hint" class="muted">PNG, JPEG, WebP, or GIF (animated is fine), up to 2 MB. Square works
					best. Your avatar is shown as a circle next to your name.</small>
				{#if session.info?.user?.avatar_url}
					<button type="button" class="secondary small" onclick={removeAvatar}>Remove avatar</button>
				{/if}
				<FeedbackLine {feedback} at="avatar" />
			</div>
		</section>

		<section class="card stack" aria-labelledby="date-time-heading" data-feedback="date-time">
			<h2 id="date-time-heading">Date and time</h2>
			<form class="stack" onsubmit={saveDateTime}>
				<div class="row">
					<div class="field">
						<label for="time-zone">Time zone</label>
						<Combobox id="time-zone" aria-label="Time zone" value={timeZone} disabled={savingDateTime}
							onchange={(value) => (timeZone = value)} placeholder={deviceTimeZoneLabel} noneLabel={deviceTimeZoneLabel}
							options={timeZoneChoices.map((zone) => ({ value: zone, label: zone.replaceAll('_', ' ') }))} />
					</div>
					<div class="field">
						<label for="date-format">Date format</label>
						<Select id="date-format" bind:value={dateFormat} disabled={savingDateTime} options={dateFormatChoices} />
					</div>
				</div>
				<small class="muted" aria-live="polite">Preview: {dateTime(previewTimestamp, timeZone || null, dateFormat || null)}</small>
				<div>
					<button type="submit" class="secondary" disabled={savingDateTime || !(timeZoneChanged || dateFormatChanged)}>
						Save date and time
					</button>
				</div>
				<FeedbackLine {feedback} at="date-time" />
			</form>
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
			{#if brand.info.seasonal !== 'off'}
				<label class="check">
					<input type="checkbox" checked={settings.seasonal_effects} onchange={setSeasonal} />
					Show seasonal effects, like snow
				</label>
			{/if}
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

		<section class="card stack" aria-labelledby="two-factor-heading">
			<h2 id="two-factor-heading">Two-factor login</h2>
			<TwoFactorSettings ondone={() => loadSession().catch(() => {})} />
		</section>

		<section class="card stack" aria-labelledby="tokens-heading" data-feedback="tokens">
			<h2 id="tokens-heading">API tokens</h2>
			<p class="muted">For your own tools, such as an uploader plugin or a script. A token reads your claims, checklists and the titles.
				Only a token you create with write access can also change your checklists and claims; make it read-only
				unless the tool needs to change something. Tools send it as
				<code>Authorization: Bearer …</code> to <code>/api/v1/</code>. Up to {MAX_TOKENS}; revoke one you no longer
				use.</p>
			{#if created}
				<div class="issued" role="status" bind:this={tokenPanel}>
					<p><strong>Token "{created.name}"</strong></p>
					<p class="muted">Copy it now and keep it private. It is not shown again.</p>
					<div class="actions">
						<input class="token" readonly value={created.token} aria-label={`Token ${created.name}`}
							onfocus={(e) => e.currentTarget.select()} />
						<button type="button" onclick={copyToken}>{copied ? 'Copied' : 'Copy'}</button>
						<button type="button" class="secondary" onclick={() => (created = null)}>Done</button>
					</div>
				</div>
			{/if}
			{#if tokens && tokens.length > 0}
				<ul class="tokens">
					{#each tokens as token (token.id)}
						<li>
							<span class="name">{token.name}</span>
							<span class="muted">{token.scope === 'write' ? 'read and write' : 'read-only'} · created {when(token.created_at)} · last used {when(token.last_used_at)}</span>
							<button type="button" class="secondary small" onclick={() => revokeToken(token)}
								aria-label={`Revoke token ${token.name}`}>Revoke</button>
						</li>
					{/each}
				</ul>
			{:else if tokens}
				<p class="muted">No tokens yet.</p>
			{/if}
			{#if tokens && tokens.length < MAX_TOKENS}
				<form class="actions" onsubmit={createToken}>
					<div class="field grow">
						<label for="token-name">Name (what it's for)</label>
						<input id="token-name" bind:value={tokenName} maxlength="64" autocomplete="off" required />
					</div>
					<div class="field">
						<label for="token-scope">Access</label>
						<select id="token-scope" bind:value={tokenScope}>
							<option value="read">Read-only</option>
							<option value="write">Read and write</option>
						</select>
					</div>
					<button type="submit" class="create">Create token</button>
				</form>
			{/if}
			<FeedbackLine {feedback} at="tokens" />
		</section>
	{/if}
</main>

<style>
	@layer components {
		.check {
			display: flex;
			align-items: center;
			gap: var(--space-2);
		}
		/* The same width as every other page, so the header and content line up. */
		main {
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
		.avatar-upload {
			gap: 0.35rem;
			max-inline-size: 22rem;
		}
		.avatar-upload button {
			justify-self: start;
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
		.issued {
			border-left: 4px solid var(--accent);
			padding-inline-start: var(--space-3);
		}
		.issued p {
			margin-block-end: var(--space-2);
		}
		input.token {
			flex: 1 1 20rem;
			font-family: var(--font-mono);
		}
		.tokens {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: var(--space-2);
		}
		.tokens li {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-3);
		}
		.tokens .name {
			font-weight: 600;
		}
		.tokens button {
			margin-inline-start: auto;
		}
		.grow {
			flex: 1 1 16rem;
		}
		form.actions {
			align-items: end;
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
		.my-labels {
			display: flex;
			flex-wrap: wrap;
			gap: 0.3rem;
			margin: 0;
		}
	}
</style>
