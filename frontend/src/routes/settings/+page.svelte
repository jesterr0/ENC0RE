<script lang="ts">
	// Settings → Group: who can claim what and how long, and who must use two-factor login.
	import { api, type Group, type Scope, type TwoFactorLevel } from '#lib/api.ts';
	import NavigationSettings from '#lib/components/NavigationSettings.svelte';
	import { session } from '#lib/session.svelte.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';
	import Select from '#lib/components/Select.svelte';

	let group = $state<Group | null>(null);
	// Loading errors. Results of actions appear beside the control used (feedback.svelte.ts).
	let error = $state<string | null>(null);
	const feedback = new Feedback();

	// Group basics
	let name = $state('');
	let scopes = $state<Scope[]>([]);
	// Svelte binds number inputs as numbers; an empty input gives null/undefined.
	let limit = $state<number | null | undefined>(null);
	let releaseRule = $state<'warn' | 'block'>('warn');
	let lifetime = $state<number | null | undefined>(null);
	let reminder = $state<number | null | undefined>(3);

	let requireTwoFactor = $state<TwoFactorLevel>('off');

	function load(g: Group) {
		group = g;
		name = g.name;
		scopes = [...g.scopes];
		limit = g.active_limit;
		releaseRule = g.existing_release_rule;
		lifetime = g.lifetime_days;
		reminder = g.reminder_days;
		requireTwoFactor = g.require_two_factor;
	}

	$effect(() => {
		api.group().then(load, (e) => (error = (e as Error).message));
	});

	const run = (fn: () => Promise<unknown>, message?: string) => feedback.run(fn, message);

	function saveBasics(event: SubmitEvent) {
		event.preventDefault();
		const active_limit = typeof limit === 'number' && limit > 0 ? limit : null;
		run(
			async () =>
				load(
					await api.updateGroup({
						name,
						scopes,
						active_limit,
						existing_release_rule: releaseRule,
						lifetime_days: typeof lifetime === 'number' && lifetime > 0 ? lifetime : null,
						reminder_days: typeof reminder === 'number' && reminder >= 0 ? reminder : 3
					})
				),
			'Group settings saved.'
		);
	}

	function saveSignIn(event: SubmitEvent) {
		event.preventDefault();
		run(async () => load(await api.updateGroup({ require_two_factor: requireTwoFactor })), 'Saved.');
	}

	function toggleScope(scope: Scope, on: boolean) {
		scopes = on ? [...new Set([...scopes, scope])] : scopes.filter((s) => s !== scope);
	}
</script>

<div class="tab" {@attach feedback.track}>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<FeedbackLine {feedback} at="top" />

	{#if group}
		<form class="card stack" onsubmit={saveBasics} aria-labelledby="basics-heading" data-feedback="basics">
			<h2 id="basics-heading">Group</h2>
			<div class="field">
				<label for="group-name">Group name</label>
				<input id="group-name" bind:value={name} required maxlength="100" autocomplete="organization" />
			</div>
			<fieldset>
				<legend>What members can claim</legend>
				<label class="inline">
					<input type="checkbox" checked={scopes.includes('movie')}
						onchange={(e) => toggleScope('movie', e.currentTarget.checked)} /> Movies
				</label>
				<label class="inline">
					<input type="checkbox" checked={scopes.includes('season')}
						onchange={(e) => toggleScope('season', e.currentTarget.checked)} /> TV seasons
				</label>
			</fieldset>
			<div class="fields">
				<div class="field">
					<label for="active-limit">Claim limit per member</label>
					<input id="active-limit" type="number" inputmode="numeric" min="1" max="1000"
						bind:value={limit} placeholder="No limit" aria-describedby="limit-hint" />
					<small id="limit-hint" class="muted">Most active claims one member can hold at once. Leave empty for no limit.</small>
				</div>
				<div class="field">
					<label for="lifetime">Days until a claim expires</label>
					<input id="lifetime" type="number" inputmode="numeric" min="1" max="3650"
						bind:value={lifetime} placeholder="Never expire" aria-describedby="lifetime-hint" />
					<small id="lifetime-hint" class="muted">Leave empty so claims never expire. Applies to new claims and renewals; emptying it also drops the deadline of every active claim.</small>
				</div>
				<div class="field">
					<label for="reminder">Reminder, days before expiry</label>
					<input id="reminder" type="number" inputmode="numeric" min="0" max="365"
						bind:value={reminder} disabled={!lifetime} />
				</div>
				<div class="field">
					<label for="release-rule">When a release already exists</label>
					<Select id="release-rule" bind:value={releaseRule} options={[
						{ value: 'warn', label: 'Warn, allow after confirming' },
						{ value: 'block', label: 'Block the claim' }
					]} />
				</div>
			</div>
			<div><button type="submit" disabled={scopes.length === 0}>Save</button></div>
			<FeedbackLine {feedback} at="basics" />
		</form>

		<form class="card stack" onsubmit={saveSignIn} aria-labelledby="sign-in-heading" data-feedback="sign-in">
			<h2 id="sign-in-heading">Sign-in</h2>
			<p class="muted">
				Two-factor login asks for a code from an authenticator app after the password. Members turn it on
				from their Account page. Someone who must have it but doesn't can only set it up until they do.
			</p>
			<div class="field">
				<label for="require-two-factor">Require two-factor login</label>
				<Select id="require-two-factor" bind:value={requireTwoFactor} options={[
					{ value: 'off', label: 'Off (members choose)' },
					{ value: 'managers', label: 'Staff (Admins and Managers)' },
					{ value: 'everyone', label: 'Everyone' }
				]} />
			</div>
			{#if requireTwoFactor !== 'off' && !session.info?.two_factor_enabled}
				<p class="muted">Turn it on for your own account first (<a href="/account">Account</a>).</p>
			{/if}
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="sign-in" />
		</form>
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}

	<NavigationSettings />
</div>

<style>
	@layer components {
		.tab {
			display: grid;
			gap: 1.5rem;
		}
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		fieldset {
			border: 1px solid var(--border);
			border-radius: 8px;
			padding: 0.75rem 1rem;
			display: grid;
			gap: 0.6rem;
		}
		/* Fields side by side, equal width, tops aligned: a hint under one must not push its neighbours down. */
		.fields {
			display: grid;
			grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
			gap: 0.6rem 1rem;
			align-items: start;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
	}
</style>
