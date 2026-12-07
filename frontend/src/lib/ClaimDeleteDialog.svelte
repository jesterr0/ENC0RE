<script lang="ts">
	// Confirms deleting a claim (DELETE /api/claims/{id}). Owners delete their
	// own unless completed; managers any. Unlike Release (cancel), nothing stays
	// in the history.
	import { api, type ClaimInfo } from './api.ts';
	import Modal from './components/Modal.svelte';
	import { session } from './session.svelte.ts';

	let { ondeleted }: { ondeleted: () => void } = $props();

	let shown = $state(false);
	let claim = $state<ClaimInfo | null>(null);
	let error = $state<string | null>(null);
	let busy = $state(false);

	export function open(target: ClaimInfo) {
		claim = target;
		error = null;
		shown = true;
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!claim) return;
		busy = true;
		error = null;
		try {
			await api.deleteClaim(claim.id);
			shown = false;
			ondeleted();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	const scope = (c: ClaimInfo) => (c.media_type === 'movie' ? 'Movie' : `Season ${c.season_number}`);
</script>

<Modal bind:open={shown} title="Delete this claim?" onclosed={() => (claim = null)}>
	{#if claim}
		<p>
			<strong>{claim.title}</strong> · {scope(claim)} · {claim.variant_label}
			{#if claim.member !== session.info?.user?.username}<span class="muted"> · claimed by {claim.member}</span>{/if}
		</p>
		<p class="muted">
			The claim and its history are removed for good.
			{#if claim.state === 'active'}Anyone can claim it again.{/if}
			{#if claim.state === 'completed'}Its contribution points go with it.{/if}
			To keep a record, release it instead.
		</p>
		<form class="stack" onsubmit={submit}>
			{#if error}<p class="error" role="alert">{error}</p>{/if}
			<div class="row-end">
				<button type="button" class="secondary" data-autofocus onclick={() => (shown = false)}>Keep</button>
				<button type="submit" class="danger" disabled={busy}>Delete</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	@layer components {
		p {
			margin: 0;
		}
		.row-end {
			display: flex;
			gap: 0.5rem;
			justify-content: end;
		}
	}
</style>
