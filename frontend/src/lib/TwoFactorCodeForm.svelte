<script lang="ts">
	// The second step of a login (docs/scope/two-factor.md): an authenticator code,
	// or a recovery code. Used by /login and by password reset links.
	import { api, ApiError, type SessionInfo } from './api.ts';

	let {
		challenge,
		onsuccess,
		onrestart
	}: {
		challenge: string;
		onsuccess: (session: SessionInfo) => void;
		/** The challenge expired or was used up: go back to the password. */
		onrestart: () => void;
	} = $props();

	let recovery = $state(false);
	let code = $state('');
	let error = $state<string | null>(null);
	let expired = $state(false);
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = null;
		try {
			onsuccess(await api.loginTwoFactor(challenge, code));
		} catch (e) {
			error = (e as Error).message;
			expired = e instanceof ApiError && (e.status === 410 || e.status === 429);
			code = '';
		} finally {
			busy = false;
		}
	}

	function toggle() {
		recovery = !recovery;
		code = '';
		error = null;
	}
</script>

<form class="card stack" onsubmit={submit}>
	<p>
		{recovery
			? 'Enter one of the recovery codes you saved when you set up two-factor login. Each works once.'
			: 'Enter the 6-digit code from your authenticator app.'}
	</p>
	<div class="field">
		<label for="two-factor-code">{recovery ? 'Recovery code' : 'Code'}</label>
		{#key recovery}
			<!-- svelte-ignore a11y_autofocus -->
			<input
				id="two-factor-code"
				name="one-time-code"
				bind:value={code}
				autocomplete={recovery ? 'off' : 'one-time-code'}
				inputmode={recovery ? 'text' : 'numeric'}
				autocapitalize="none"
				autocorrect="off"
				spellcheck="false"
				maxlength={recovery ? 32 : 7}
				enterkeyhint="done"
				autofocus
				required
			/>
		{/key}
	</div>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if expired}
		<button type="button" onclick={onrestart}>Sign in again</button>
	{:else}
		<button type="submit" disabled={busy}>Verify</button>
	{/if}
	<div class="actions">
		<button type="button" class="secondary" onclick={toggle}>
			{recovery ? 'Use your authenticator app' : 'Use a recovery code'}
		</button>
		{#if !expired}<button type="button" class="secondary" onclick={onrestart}>Start over</button>{/if}
	</div>
	<p class="muted small">Lost your device and your recovery codes? Ask a manager to reset two-factor login.</p>
</form>

<style>
	@layer components {
		p {
			margin: 0;
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-2);
		}
		.small {
			font-size: var(--text-sm);
		}
	}
</style>
