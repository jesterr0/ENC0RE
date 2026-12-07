<script lang="ts">
	import { goto } from '$app/navigation';
	import { api } from '#lib/api.ts';
	import { applySession } from '#lib/session.svelte.ts';

	// Mirrors USERNAME_PATTERN in backend/src/enc0re/web/routes/auth.py.
	// The pattern attribute compiles with the `v` flag, where a literal hyphen
	// inside a class must be escaped, so the string needs a real backslash.
	const USERNAME_PATTERN = String.raw`[A-Za-z0-9_.\-]{2,64}`;

	let error = $state<string | null>(null);
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const form = new FormData(event.currentTarget as HTMLFormElement);
		busy = true;
		error = null;
		try {
			applySession(
				await api.setup(
					String(form.get('group_name')),
					String(form.get('username')),
					String(form.get('new-password')),
					String(form.get('setup_token'))
				)
			);
			goto('/', { replace: true });
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main class="narrow">
	<h1>Set up your group</h1>
	<p class="muted">Enter the setup token configured by the server operator, or run <code>enc0re create-manager NAME</code> on the server.</p>
	<form class="card stack" onsubmit={submit}>
		<div class="field">
			<label for="setup_token">Operator setup token</label>
			<input id="setup_token" name="setup_token" type="password" autocomplete="off" required maxlength="512" />
		</div>
		<div class="field">
			<label for="group_name">Group name</label>
			<input id="group_name" name="group_name" autocomplete="organization" required maxlength="100" />
		</div>
		<div class="field">
			<label for="username">Manager username</label>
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
			<small id="username-hint" class="muted">2–64 letters, digits, dots, dashes, or underscores.</small>
		</div>
		<div class="field">
			<label for="new-password">Password</label>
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
		<button type="submit" disabled={busy}>Create manager</button>
	</form>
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
