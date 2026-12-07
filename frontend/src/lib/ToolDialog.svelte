<script lang="ts">
	// Managers: add a tool or edit one (docs/scope/tools.md).
	//   <ToolDialog bind:this={dialog} limits={page.limits} onsaved={reload} />
	//   dialog.open()            // a new tool
	//   dialog.open(tool)        // edit
	import { api, type ToolInfo, type ToolsPage } from './api.ts';
	import MarkdownField from './MarkdownField.svelte';
	import Modal from './components/Modal.svelte';

	let { limits, onsaved }: { limits: ToolsPage['limits']; onsaved: () => void } = $props();

	let shown = $state(false);
	let editing = $state<ToolInfo | null>(null);
	let name = $state('');
	let downloadUrl = $state('');
	let description = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);

	export function open(tool: ToolInfo | null = null) {
		editing = tool;
		name = tool?.name ?? '';
		downloadUrl = tool?.download_url ?? '';
		description = tool?.description ?? '';
		error = null;
		shown = true;
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = null;
		const body = { name, description, download_url: downloadUrl.trim() || null };
		try {
			if (editing) await api.updateTool(editing.id, body);
			else await api.createTool(body);
			shown = false;
			onsaved();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<Modal bind:open={shown} dismissable={false} title={editing ? `Edit ${editing.name}` : 'Add a tool'}
	class="tool-dialog sm:max-w-2xl">
	<form class="stack" onsubmit={submit}>
		<div class="field">
			<label for="tool-name">Name</label>
			<input id="tool-name" bind:value={name} maxlength={limits.name} required />
		</div>
		<div class="field">
			<label for="tool-url">Download link</label>
			<input id="tool-url" type="url" bind:value={downloadUrl} maxlength={limits.download_url}
				placeholder="https://…" aria-describedby="tool-url-hint" />
			<small id="tool-url-hint" class="muted">Where members get it. Optional.</small>
		</div>
		<MarkdownField id="tool-description" label="Description" bind:value={description}
			maxlength={limits.description} rows={5} />
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<div class="row-end">
			<button type="button" class="secondary" onclick={() => (shown = false)}>Cancel</button>
			<button type="submit" disabled={busy || !name.trim()}>{editing ? 'Save' : 'Add tool'}</button>
		</div>
	</form>
</Modal>

<style>
	@layer components {
		input {
			width: 100%;
		}
	}
</style>
