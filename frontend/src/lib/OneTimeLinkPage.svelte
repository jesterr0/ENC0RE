<script lang="ts">
	// Shared page for /join/<token> (invite) and /reset/<token> (password reset).
	import { goto } from '$app/navigation';
	import { api, isChallenge, type LinkInfo, type SessionInfo } from './api.ts';
	import { applySession, session } from './session.svelte.ts';
	import { brand } from './branding.svelte.ts';
	import SignInBackdrop from './SignInBackdrop.svelte';
	import TwoFactorCodeForm from './TwoFactorCodeForm.svelte';

	let { token, expect }: { token: string; expect: LinkInfo['kind'] } = $props();

	// Mirrors USERNAME_PATTERN in backend/src/enc0re/web/routes/auth.py. The pattern
	// attribute compiles with the `v` flag, so the hyphen needs a real backslash.
	const USERNAME_PATTERN = String.raw`[A-Za-z0-9_.\-]{2,64}`;

	let info = $state<LinkInfo | null>(null);
	let gone = $state<string | null>(null);
	let error = $state<string | null>(null);
	let busy = $state(false);
	// A reset for an account with two-factor on: the new password is set, the code is still asked.
	let challenge = $state<string | null>(null);

	function signedIn(result: SessionInfo) {
		applySession(result);
		goto('/', { replace: true });
	}

	$effect(() => {
		api
			.linkInfo(token)
			.then((i) => {
				if (i.kind === expect) info = i;
				else gone = 'This link is not valid here.';
			})
			.catch((e) => (gone = e.message));
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		const password = String(form.get('new-password'));
		busy = true;
		error = null;
		try {
			const result =
				expect === 'invite'
					? await api.acceptInvite(token, String(form.get('username')), password)
					: await api.resetPassword(token, password);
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
	{#if gone}
		<h1>Link unavailable</h1>
		<p class="error" role="alert">{gone}</p>
		<p><a href="/login">Go to sign in</a></p>
	{:else if !info}
		<p class="muted">Checking link…</p>
	{:else if challenge}
		<h1>Password changed</h1>
		<p class="muted">Your account has two-factor login on, so sign in with a code to finish.</p>
		<TwoFactorCodeForm {challenge} onsuccess={signedIn} onrestart={() => goto('/login', { replace: true })} />
	{:else}
		<h1>
			{#if expect === 'invite'}
				Join {info.group_name || 'the group'}
			{:else}
				Choose a new password
			{/if}
		</h1>
		{#if session.info?.user}
			<p class="muted">
				You are signed in as {session.info.user.username}. Continuing signs you in as
				{expect === 'invite' ? 'the new account' : info.username}.
			</p>
		{/if}
		<form class="card stack" onsubmit={submit}>
			{#if expect === 'invite'}
				<p class="muted">You're invited as a {info.role}.</p>
				<div class="field">
					<label for="username">Username</label>
					<input
						id="username"
						name="username"
						autocomplete="username"
						autocapitalize="none"
						autocorrect="off"
						spellcheck="false"
						required
						pattern={USERNAME_PATTERN}
						aria-describedby="username-hint"
					/>
					<small id="username-hint" class="muted"
						>2–64 letters, digits, dots, dashes, or underscores.</small
					>
				</div>
			{:else}
				<!-- Lets password managers attach the new password to the right account. -->
				<input type="text" name="username" autocomplete="username" value={info.username} hidden
					readonly />
				<p class="muted">Account: <strong>{info.username}</strong></p>
			{/if}
			<div class="field">
				<label for="new-password">{expect === 'invite' ? 'Password' : 'New password'}</label>
				<input
					id="new-password"
					name="new-password"
					type="password"
					autocomplete="new-password"
					required
					minlength="10"
					aria-describedby="password-hint"
				/>
				<small id="password-hint" class="muted">At least 10 characters.</small>
			</div>
			{#if error}<p class="error" role="alert">{error}</p>{/if}
			<button type="submit" disabled={busy}>
				{expect === 'invite' ? 'Create account' : 'Set password and sign in'}
			</button>
		</form>
	{/if}
</main>

<style>
	@layer components {
		.narrow {
			max-width: 26rem;
			margin: 3rem auto;
			padding: 0 1rem;
		}
	}
</style>
