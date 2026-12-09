<script lang="ts">
	// An icon button that copies `text`. The bubble beside it is both the visible
	// feedback and the live region ("Copied" / "Copy failed"); it stays in the
	// accessibility tree (hidden with opacity) so the message is announced.
	// Stable hook for custom CSS (docs/operating/theming.md): .copy-button.
	import Check from '@lucide/svelte/icons/check';
	import Copy from '@lucide/svelte/icons/copy';
	import Hint from './components/Hint.svelte';

	let { text, label }: { text: string; /** Names what is copied: "Copy the title". */ label: string } =
		$props();

	let status = $state<'idle' | 'copied' | 'failed'>('idle');
	let message = $state('');
	let timer: ReturnType<typeof setTimeout> | undefined;
	// VoiceOver skips a message identical to the last one; a no-break space makes it differ.
	let last = '';

	async function copy() {
		clearTimeout(timer);
		status = 'idle';
		message = '';
		let ok = true;
		try {
			await navigator.clipboard.writeText(text);
		} catch {
			ok = false; // no clipboard (plain http) or permission denied
		}
		let next = ok ? 'Copied' : 'Copy failed';
		if (next === last) next += String.fromCharCode(0xa0);
		last = next;
		status = ok ? 'copied' : 'failed';
		requestAnimationFrame(() => (message = next));
		timer = setTimeout(() => {
			status = 'idle';
			message = '';
		}, 2000);
	}
</script>

<span class="copy">
	<Hint text={label}>
		{#snippet trigger(props)}
			<button
				{...props}
				type="button"
				class="copy-button"
				aria-label={label}
				data-copied={status === 'copied' ? '' : undefined}
				data-failed={status === 'failed' ? '' : undefined}
				onclick={copy}
			>
				{#if status === 'copied'}<Check aria-hidden="true" />{:else}<Copy aria-hidden="true" />{/if}
			</button>
		{/snippet}
	</Hint>
	<span class="tip" role="status" data-shown={message ? '' : undefined}>{message}</span>
</span>

<style>
	@layer components {
		.copy {
			position: relative;
			display: inline-flex;
			vertical-align: middle;
		}
		.copy-button {
			display: inline-grid;
			place-items: center;
			min-inline-size: 1.75rem;
			min-block-size: 1.75rem;
			padding: 0.2rem;
			border: 1px solid transparent;
			border-radius: var(--radius-sm);
			background: transparent;
			color: var(--muted);
			cursor: pointer;
		}
		.copy-button:hover,
		.copy-button:focus-visible {
			border-color: var(--border);
			color: var(--text);
		}
		.copy-button[data-copied] {
			color: var(--accent);
		}
		.copy-button[data-failed] {
			color: var(--danger);
		}
		.copy-button :global(svg) {
			inline-size: 1rem;
			block-size: 1rem;
		}
		.tip {
			position: absolute;
			inset-block-end: calc(100% + 0.25rem);
			inset-inline-start: 50%;
			translate: -50% 0;
			padding: 0.1rem 0.45rem;
			border-radius: var(--radius-sm);
			background: var(--raised, var(--surface));
			border: 1px solid var(--border);
			color: var(--text);
			font-size: var(--text-xs);
			font-weight: 500;
			white-space: nowrap;
			pointer-events: none;
			opacity: 0;
			transition: opacity 0.15s;
		}
		.tip[data-shown] {
			opacity: 1;
		}
	}
</style>
