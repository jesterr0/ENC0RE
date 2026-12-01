<script lang="ts">
	import { goto } from '$app/navigation';
	import { api } from '#lib/api.ts';
	import { applySession, session } from '#lib/session.svelte.ts';

	let error = $state<string | null>(null);
	let busy = $state(false);
	let showPassword = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		busy = true;
		error = null;
		try {
			applySession(
				await api.login(String(form.get('username')), String(form.get('current-password')))
			);
			goto('/browse', { replace: true });
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main class="narrow">
	<h1>Sign in{session.info?.group_name ? ` to ${session.info.group_name}` : ''}</h1>
	<form class="card stack" onsubmit={submit}>
		<div class="field">
			<label for="username">Username</label>
			<input
				id="username"
				name="username"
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
		<p class="muted small">Forgot your password? Ask a manager to reset it.</p>
	</form>
</main>

<style>
	.narrow {
		max-width: 26rem;
		margin: 3rem auto;
		padding: 0 1rem;
	}
	.inline {
		display: flex;
		gap: 0.4rem;
		align-items: center;
		font-size: 0.9rem;
	}
	.small {
		font-size: 0.85rem;
		margin: 0;
	}
</style>
