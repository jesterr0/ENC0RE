<script lang="ts">
	import { api, type ClaimInfo } from '#lib/api.ts';

	let claims = $state<ClaimInfo[] | null>(null);
	let error = $state<string | null>(null);
	let pending = $state<ClaimInfo | null>(null);
	let dialog: HTMLDialogElement;

	async function reload() {
		try {
			claims = await api.myClaims();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	function askCancel(claim: ClaimInfo) {
		pending = claim;
		dialog.showModal();
	}

	async function onClose() {
		const choice = dialog.returnValue;
		dialog.returnValue = '';
		if (choice !== 'release' || !pending) return;
		error = null;
		try {
			await api.cancelClaim(pending.id);
			await reload();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	function scope(c: ClaimInfo) {
		return c.media_type === 'movie' ? 'Movie' : `Season ${c.season_number}`;
	}
</script>

<main>
	<h1>My claims</h1>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if claims === null}
		<p class="muted">Loading…</p>
	{:else if claims.length === 0}
		<p class="muted">No active claims. <a href="/browse">Find something to claim.</a></p>
	{:else}
		<ul class="list">
			{#each claims as c (c.id)}
				<li class="card">
					<div>
						<strong>{c.title}</strong>
						<span class="muted">· {scope(c)} · {c.variant_label}</span>
						<div class="muted small">Claimed {new Date(c.created_at).toLocaleDateString()}</div>
					</div>
					<button type="button" class="secondary" onclick={() => askCancel(c)}>Release</button>
				</li>
			{/each}
		</ul>
	{/if}
</main>

<dialog bind:this={dialog} aria-labelledby="release-title" onclose={onClose}>
	<h1 id="release-title">Release this claim?</h1>
	{#if pending}
		<p>
			<strong>{pending.title}</strong> · {scope(pending)} · {pending.variant_label}. Anyone can claim it
			again. Your claim stays in history as cancelled.
		</p>
	{/if}
	<form method="dialog" class="actions">
		<!-- The dialog guide puts initial focus on the safe action of a destructive confirm. -->
		<!-- svelte-ignore a11y_autofocus -->
		<button value="keep" class="secondary" autofocus>Keep</button>
		<button value="release">Release</button>
	</form>
</dialog>

<style>
	main {
		max-width: 48rem;
		margin: 0 auto;
		padding: 1rem 1.5rem 3rem;
	}
	.list {
		list-style: none;
		padding: 0;
		margin: 0;
		display: grid;
		gap: 0.6rem;
	}
	.list li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
	}
	.small {
		font-size: 0.85rem;
	}
	dialog h1 {
		font-size: 1.25rem;
		margin: 0 0 0.75rem;
	}
	.actions {
		display: flex;
		justify-content: end;
		gap: 0.5rem;
	}
</style>
