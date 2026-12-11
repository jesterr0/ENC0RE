<script lang="ts">
	import { timestampDate } from '#lib/format.ts';
	// Account → Two-factor login (docs/scope/two-factor.md): set it up with an
	// authenticator app, see and renew recovery codes, turn it off. Also the whole
	// page while the group requires it and it's off (the root layout).
	import { api, type TwoFactorEnrolment, type TwoFactorStatus } from './api.ts';
	import { session } from './session.svelte.ts';

	let { ondone }: { ondone?: () => void } = $props();

	let status = $state<TwoFactorStatus | null>(null);
	// The open form: password to start, code to confirm, or a change while it's on.
	let step = $state<'idle' | 'password' | 'confirm' | 'renew' | 'off'>('idle');
	let enrolment = $state<TwoFactorEnrolment | null>(null);
	let codes = $state<string[] | null>(null);
	let copied = $state(false);
	let password = $state('');
	let code = $state('');
	let error = $state<string | null>(null);
	let busy = $state(false);

	const qrSrc = $derived(
		enrolment ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(enrolment.qr_svg)}` : ''
	);
	const groupedSecret = $derived(enrolment?.secret.match(/.{1,4}/g)?.join(' ') ?? '');

	$effect(() => {
		api.twoFactor().then(
			(s) => (status = s),
			(e) => (error = (e as Error).message)
		);
	});

	function open(next: typeof step) {
		step = next;
		password = '';
		code = '';
		error = null;
	}

	async function act(fn: () => Promise<void>) {
		busy = true;
		error = null;
		try {
			await fn();
		} catch (e) {
			error = (e as Error).message;
			code = '';
		} finally {
			busy = false;
		}
	}

	const start = (event: SubmitEvent) => {
		event.preventDefault();
		act(async () => {
			enrolment = await api.startTwoFactor(password);
			open('confirm');
		});
	};

	const confirm = (event: SubmitEvent) => {
		event.preventDefault();
		act(async () => {
			const out = await api.confirmTwoFactor(code);
			status = out.status;
			codes = out.recovery_codes;
			enrolment = null;
			open('idle');
		});
	};

	const renew = (event: SubmitEvent) => {
		event.preventDefault();
		act(async () => {
			const out = await api.newRecoveryCodes(password, code);
			status = out.status;
			codes = out.recovery_codes;
			open('idle');
		});
	};

	const turnOff = (event: SubmitEvent) => {
		event.preventDefault();
		act(async () => {
			status = await api.turnOffTwoFactor(password, code);
			open('idle');
			ondone?.();
		});
	};

	function savedCodes() {
		codes = null;
		copied = false;
		ondone?.();
	}

	async function copyCodes() {
		if (!codes) return;
		await navigator.clipboard.writeText(codes.join('\n'));
		copied = true;
	}

	function downloadCodes() {
		if (!codes) return;
		const site = session.info?.group_name || 'Enc0re';
		const who = session.info?.user?.username ?? '';
		const text = `${site} recovery codes for ${who}\nEach code works once.\n\n${codes.join('\n')}\n`;
		const link = document.createElement('a');
		link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
		link.download = 'recovery-codes.txt';
		link.click();
		URL.revokeObjectURL(link.href);
	}

	function when(value: string) {
		return timestampDate(value);
	}
</script>

<div class="stack two-factor">
	{#if codes}
		<div class="issued" role="status">
			<p><strong>Your recovery codes</strong></p>
			<p class="muted">
				Save them somewhere safe, away from your phone. Each one signs you in once if you lose your
				authenticator app. They are not shown again.
			</p>
			<ol class="codes">
				{#each codes as c (c)}<li><code>{c}</code></li>{/each}
			</ol>
			<div class="actions">
				<button type="button" class="secondary" onclick={copyCodes}>{copied ? 'Copied' : 'Copy'}</button>
				<button type="button" class="secondary" onclick={downloadCodes}>Download</button>
				<button type="button" onclick={savedCodes}>I've saved them</button>
			</div>
		</div>
	{:else if !status}
		{#if !error}<p class="muted">Loading…</p>{/if}
	{:else if !status.enabled}
		{#if step === 'idle'}
			<p>
				Off. With it on, signing in also asks for a code from an authenticator app on your phone, such as
				Aegis, 2FAS, Google Authenticator or 1Password.
			</p>
			<div><button type="button" onclick={() => open('password')}>Set up</button></div>
		{:else if step === 'password'}
			<form class="stack" onsubmit={start}>
				<div class="field">
					<label for="two-factor-password">Your password</label>
					<input id="two-factor-password" type="password" bind:value={password}
						autocomplete="current-password" required />
				</div>
				<div class="actions">
					<button type="submit" disabled={busy}>Continue</button>
					<button type="button" class="secondary" onclick={() => open('idle')}>Cancel</button>
				</div>
			</form>
		{:else if step === 'confirm' && enrolment}
			<form class="stack" onsubmit={confirm}>
				<p>Scan this with your authenticator app, then enter the code it shows.</p>
				<img class="qr" src={qrSrc} alt="QR code for your authenticator app" width="200" height="200" />
				<details>
					<summary>Can't scan it?</summary>
					<p class="muted">Enter this key in the app (time-based, 6 digits):</p>
					<code class="secret">{groupedSecret}</code>
				</details>
				<div class="field">
					<label for="two-factor-confirm">Code from the app</label>
					<input id="two-factor-confirm" bind:value={code} autocomplete="one-time-code"
						inputmode="numeric" maxlength="7" required />
				</div>
				<div class="actions">
					<button type="submit" disabled={busy}>Turn on</button>
					<button type="button" class="secondary" onclick={() => { enrolment = null; open('idle'); }}>Cancel</button>
				</div>
			</form>
		{/if}
	{:else}
		<p>
			On since {when(status.enabled_at ?? '')}. {status.recovery_codes_left} recovery
			code{status.recovery_codes_left === 1 ? '' : 's'} left.
		</p>
		{#if status.recovery_codes_left < status.recovery_codes_low}
			<p class="error">Few recovery codes left: make new ones so a lost phone doesn't lock you out.</p>
		{/if}
		{#if step === 'renew' || step === 'off'}
			<form class="stack" onsubmit={step === 'renew' ? renew : turnOff}>
				<p class="muted">
					{step === 'renew'
						? 'New codes replace the old ones, which stop working.'
						: 'Signing in will ask only for your password again.'}
				</p>
				<div class="row">
					<div class="field">
						<label for="two-factor-password">Your password</label>
						<input id="two-factor-password" type="password" bind:value={password}
							autocomplete="current-password" required />
					</div>
					<div class="field">
						<label for="two-factor-code">{step === 'off' ? 'Code from the app, or a recovery code' : 'Code from the app'}</label>
						<input id="two-factor-code" bind:value={code} autocomplete="one-time-code"
							inputmode={step === 'off' ? 'text' : 'numeric'} maxlength="32" required />
					</div>
				</div>
				<div class="actions">
					<button type="submit" disabled={busy}>{step === 'renew' ? 'Make new codes' : 'Turn off'}</button>
					<button type="button" class="secondary" onclick={() => open('idle')}>Cancel</button>
				</div>
			</form>
		{:else}
			<div class="actions">
				<button type="button" class="secondary" onclick={() => open('renew')}>New recovery codes</button>
				{#if status.required}
					<span class="muted">The group requires two-factor login for your account.</span>
				{:else}
					<button type="button" class="secondary" onclick={() => open('off')}>Turn off</button>
				{/if}
			</div>
		{/if}
	{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
</div>

<style>
	@layer components {
		p {
			margin: 0;
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-2);
			align-items: center;
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: var(--space-3);
			align-items: end;
		}
		.issued {
			border-left: 4px solid var(--accent);
			padding-inline-start: var(--space-3);
			display: grid;
			gap: var(--space-2);
		}
		.codes {
			display: grid;
			grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr));
			gap: var(--space-1) var(--space-4);
			margin: 0;
			padding-inline-start: 1.5rem;
			font-family: var(--font-mono);
		}
		/* QR codes need dark on light to scan, whatever the theme. */
		.qr {
			background: #fff;
			padding: var(--space-2);
			border-radius: var(--radius-lg);
			inline-size: 200px;
			block-size: auto;
		}
		.secret {
			display: inline-block;
			margin-block-start: var(--space-1);
			font-family: var(--font-mono);
			user-select: all;
			word-break: break-all;
		}
	}
</style>
