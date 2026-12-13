<script lang="ts">
	import { brand } from '#lib/branding.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, isChallenge, type SessionInfo } from '#lib/api.ts';
	import { applySession, session } from '#lib/session.svelte.ts';
	import SignInBackdrop from '#lib/SignInBackdrop.svelte';
	import TwoFactorCodeForm from '#lib/TwoFactorCodeForm.svelte';
	import { returnPath } from '#lib/returnPath.ts';

	let error = $state<string | null>(null);
	let busy = $state(false);
	let showPassword = $state(false);
	// Set when the password was right and the account has two-factor on.
	let challenge = $state<string | null>(null);
	let username = $state('');
	// "Forgot your password?": ask the Admins for a reset link (nothing is emailed).
	let forgot = $state(false);
	let resetAsked = $state(false);

	function showForgot(on: boolean) {
		forgot = on;
		resetAsked = false;
		error = null;
	}

	async function askForReset(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = null;
		try {
			await api.requestPasswordReset(username.trim());
			resetAsked = true;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function signedIn(info: SessionInfo) {
		// A full load: the page asked for may be served outside the app (the guide).
		const next = returnPath(page.url);
		if (next) return location.assign(next);
		applySession(info);
		goto('/', { replace: true });
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		busy = true;
		error = null;
		try {
			const result = await api.login(String(form.get('username')), String(form.get('current-password')));
			if (isChallenge(result)) challenge = result.challenge;
			else signedIn(result);
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

{#if brand.info?.background_url}<SignInBackdrop url={brand.info.background_url} />{/if}

<main class="narrow" class:on-picture={!!brand.info?.background_url}>
	{#if brand.info?.logo_url}<img class="logo" src={brand.info.logo_url} alt="" />{/if}
	<h1>{forgot ? 'Reset your password' : `Sign in${brand.info?.site_name ? ` to ${brand.info.site_name}` : ''}`}</h1>
	{#if forgot}
		{#if resetAsked}
			<div class="card stack" role="status">
				<p>Your request is in. If <strong>{username.trim()}</strong> is an account here, an Admin will see it
					and send you a one-time reset link through the group's usual channels.</p>
				<p class="muted small">There's no need to ask again. Signing in, or the link being sent, closes the request.</p>
				<button type="button" class="secondary" onclick={() => showForgot(false)}>Back to sign in</button>
			</div>
		{:else}
			<form class="card stack" onsubmit={askForReset}>
				<p class="muted small">Nothing is emailed. Your request goes to the group's Admins, who send you a
					one-time reset link themselves.</p>
				<div class="field">
					<label for="reset-username">Username</label>
					<input
						id="reset-username"
						bind:value={username}
						autocomplete="username"
						autocapitalize="none"
						autocorrect="off"
						spellcheck="false"
						maxlength="64"
						required
					/>
				</div>
				{#if error}<p class="error" role="alert">{error}</p>{/if}
				<button type="submit" disabled={busy}>Ask for a reset link</button>
				<button type="button" class="secondary" onclick={() => showForgot(false)}>Back to sign in</button>
			</form>
		{/if}
	{:else if challenge}
		<TwoFactorCodeForm {challenge} onsuccess={signedIn} onrestart={() => (challenge = null)} />
	{:else}
	<form class="card stack" onsubmit={submit}>
		<div class="field">
			<label for="username">Username</label>
			<input
				id="username"
				name="username"
				bind:value={username}
				autocomplete="username"
				autocapitalize="none"
				autocorrect="off"
				spellcheck="false"
				enterkeyhint="next"
				required
			/>
		</div>
		<div class="field">
			<label for="current-password">Password</label>
			<input
				id="current-password"
				name="current-password"
				type={showPassword ? 'text' : 'password'}
				autocomplete="current-password"
				enterkeyhint="done"
				required
			/>
			<label class="inline">
				<input type="checkbox" bind:checked={showPassword} /> Show password
			</label>
		</div>
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<button type="submit" disabled={busy}>Sign in</button>
		<button type="button" class="link small" onclick={() => showForgot(true)}>Forgot your password?</button>
	</form>
	{/if}
</main>

<style>
	@layer components {
		.logo {
			display: block;
			max-block-size: 64px;
			max-inline-size: 12rem;
			margin-block-end: 0.5rem;
		}
		.narrow {
			max-width: 26rem;
			margin: 3rem auto;
			padding: 0 1rem;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
			font-size: var(--text-sm);
		}
		.small {
			font-size: var(--text-sm);
			margin: 0;
		}
		button.link {
			justify-self: start;
			background: none;
			border: 0;
			padding: 0;
			color: var(--accent);
			text-decoration: underline;
			cursor: pointer;
		}
	}
</style>
