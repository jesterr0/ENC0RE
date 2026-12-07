<script lang="ts">
	// Shows a freshly issued one-time link. The server keeps only a hash, so this
	// is the only time the full link can be seen.
	import type { IssuedLink } from './api.ts';

	let { link, label, ondismiss }: { link: IssuedLink; label: string; ondismiss: () => void } =
		$props();

	const url = $derived(new URL(link.path, window.location.origin).href);
	let copied = $state(false);

	async function copy() {
		await navigator.clipboard.writeText(url);
		copied = true;
	}
</script>

<div class="issued card" role="status">
	<p><strong>{label}</strong></p>
	<p class="muted">
		Send this link privately. It works once and expires {new Date(link.expires_at).toLocaleString()}.
		It is not shown again.
	</p>
	<div class="row">
		<input readonly value={url} aria-label={label} onfocus={(e) => e.currentTarget.select()} />
		<button type="button" onclick={copy}>{copied ? 'Copied' : 'Copy'}</button>
		<button type="button" class="secondary" onclick={ondismiss}>Done</button>
	</div>
</div>

<style>
	@layer components {
		.issued {
			border-left: 4px solid var(--accent);
			margin-block: 1rem;
		}
		.issued p {
			margin: 0 0 0.5rem;
		}
		.row {
			display: flex;
			gap: 0.5rem;
			flex-wrap: wrap;
		}
		.row input {
			flex: 1;
			min-width: 16rem;
			font-family: ui-monospace, monospace;
		}
	}
</style>
