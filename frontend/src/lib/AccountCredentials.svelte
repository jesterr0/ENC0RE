<script lang="ts">
	import { onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';

	let { username }: { username: string } = $props();
	let email = $state('');
	let emailPassword = $state('');
	let emailLoaded = $state(false);
	let loadingEmail = $state(false);
	let savingEmail = $state(false);
	let savingPassword = $state(false);
	const emailFeedback = new Feedback();
	const passwordFeedback = new Feedback();

	onMount(() => { loadEmail(); });

	async function loadEmail() {
		loadingEmail = true;
		emailLoaded = await emailFeedback.run(async () => {
			email = (await api.contactEmail()).email ?? '';
		});
		loadingEmail = false;
	}

	async function saveEmail(event: SubmitEvent) {
		event.preventDefault();
		if (savingEmail) return;
		savingEmail = true;
		await emailFeedback.run(async () => {
			const updated = await api.updateContactEmail(email.trim() || null, emailPassword);
			emailPassword = '';
			email = updated.email ?? '';
		}, 'Contact email saved.');
		savingEmail = false;
	}

	async function savePassword(event: SubmitEvent) {
		event.preventDefault();
		if (savingPassword) return;
		const form = event.currentTarget as HTMLFormElement;
		const fields = new FormData(form);
		const password = String(fields.get('new-password'));
		if (password !== fields.get('confirm-password')) {
			passwordFeedback.show('error', 'The new passwords do not match.');
			return;
		}
		savingPassword = true;
		await passwordFeedback.run(async () => {
			await api.changePassword(String(fields.get('current-password')), password);
			form.reset();
		}, 'Password changed. You are signed out on other browsers and devices.');
		savingPassword = false;
	}
</script>

<section class="card stack" aria-labelledby="contact-email-heading">
	<h2 id="contact-email-heading">Contact email</h2>
	{#if loadingEmail}
		<p class="muted">Loading contact email…</p>
	{:else if emailLoaded}
		<form class="stack" onsubmit={saveEmail}>
			<div class="field">
				<label for="contact-email">Email address</label>
				<input id="contact-email" name="email" type="email" autocomplete="email" maxlength="254"
					aria-describedby="contact-email-hint" bind:value={email} disabled={savingEmail} />
				<small id="contact-email-hint" class="muted">Optional. Leave blank to remove your contact email.</small>
			</div>
			<div class="field">
				<label for="email-current-password">Current password</label>
				<input id="email-current-password" name="current-password" type="password"
					autocomplete="current-password" bind:value={emailPassword}
					required maxlength="1024" disabled={savingEmail} />
			</div>
			<div><button type="submit" disabled={savingEmail}>Save contact email</button></div>
		</form>
	{:else}
		<div><button type="button" class="secondary" onclick={loadEmail}>Retry</button></div>
	{/if}
	<FeedbackLine feedback={emailFeedback} />
</section>

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		form {
			max-inline-size: 28rem;
		}
	}
</style>

<section class="card stack" aria-labelledby="password-heading">
	<h2 id="password-heading">Change password</h2>
	<form class="stack" onsubmit={savePassword}>
		<input name="username" autocomplete="username" value={username} hidden />
		<div class="field">
			<label for="current-password">Current password</label>
			<input id="current-password" name="current-password" type="password"
				autocomplete="current-password" required maxlength="1024" disabled={savingPassword} />
		</div>
		<div class="field">
			<label for="new-password">New password</label>
			<input id="new-password" name="new-password" type="password" autocomplete="new-password"
				aria-describedby="new-password-hint" required minlength="10" maxlength="1024" disabled={savingPassword} />
			<small id="new-password-hint" class="muted">Use at least 10 characters.</small>
		</div>
		<div class="field">
			<label for="confirm-password">Confirm new password</label>
			<input id="confirm-password" name="confirm-password" type="password" autocomplete="new-password"
				required minlength="10" maxlength="1024" disabled={savingPassword} />
		</div>
		<div><button type="submit" disabled={savingPassword}>Change password</button></div>
	</form>
	<FeedbackLine feedback={passwordFeedback} />
</section>
