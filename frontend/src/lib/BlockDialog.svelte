<script lang="ts" module>
	export interface BlockTarget {
		media_type: 'movie' | 'tv';
		tmdb_id: number;
		title: string;
		/** Season choices; empty keeps season_number as given. */
		seasons: number[];
		season_number: number | null;
		reason: string;
		/** True when a block exists, so the dialog edits its reason. */
		editing: boolean;
	}
</script>

<script lang="ts">
	// Managers: block new claims on a title or one season, or change a block's
	// reason (docs/scope/blocked-titles.md). Used by the title page and by
	// Settings → Blocked titles.
	//   <BlockDialog bind:this={dialog} onsaved={(activeClaims) => …} />
	//   dialog.open({ media_type, tmdb_id, title, seasons: [1, 2], season_number: null, reason: '' })
	// `seasons` lists the choices; empty for a movie, or to edit one block as it is.
	import { api } from './api.ts';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';

	const MAX_REASON = 500;

	let { onsaved }: { onsaved: (activeClaims: number) => void } = $props();

	let shown = $state(false);
	let target = $state<BlockTarget | null>(null);
	let scope = $state('');
	let reason = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);

	export function open(t: BlockTarget) {
		target = t;
		scope = t.season_number === null ? '' : String(t.season_number);
		reason = t.reason;
		error = null;
		shown = true;
	}

	const scopeLabel = (season: number | null) =>
		season === null
			? target?.media_type === 'movie'
				? 'The movie'
				: 'The whole series'
			: season === 0
				? 'Specials'
				: `Season ${season}`;

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!target) return;
		busy = true;
		error = null;
		try {
			const r = await api.setBlock({
				media_type: target.media_type,
				tmdb_id: target.tmdb_id,
				season_number: scope === '' ? null : Number(scope),
				reason
			});
			shown = false;
			onsaved(r.active_claims);
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<Modal bind:open={shown} dismissable={false} title={target?.editing ? 'Edit block' : 'Block claims?'}
	class="block-dialog">
	{#if target}
		<p><strong>{target.title}</strong></p>
		<p class="muted">
			Members can't claim it while it is blocked. Active claims stay, and releases are still recorded.
		</p>
		<form class="stack" onsubmit={submit}>
			{#if target.media_type === 'tv' && target.seasons.length}
				<div class="field">
					<label for="block-scope">Block</label>
					<Select id="block-scope" bind:value={scope}
						options={[
							{ value: '', label: scopeLabel(null) },
							...target.seasons.map((n) => ({ value: String(n), label: scopeLabel(n) }))
						]} />
				</div>
			{:else}
				<p>Block: {scopeLabel(target.season_number)}</p>
			{/if}
			<div class="field">
				<label for="block-reason">Reason (members see it)</label>
				<textarea id="block-reason" bind:value={reason} maxlength={MAX_REASON} rows="3" required></textarea>
				<p class="subtle">{reason.trim().length} / {MAX_REASON}</p>
			</div>
			{#if error}<p class="error" role="alert">{error}</p>{/if}
			<div class="row-end">
				<button type="button" class="secondary" onclick={() => (shown = false)}>Cancel</button>
				<button type="submit" disabled={busy || !reason.trim()}>{target.editing ? 'Save' : 'Block'}</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	@layer components {
		p {
			margin: 0;
		}
		textarea {
			width: 100%;
			resize: vertical;
		}
		.subtle {
			font-size: var(--text-sm);
		}
	}
</style>
