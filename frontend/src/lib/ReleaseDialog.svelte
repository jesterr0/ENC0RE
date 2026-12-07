<script lang="ts">
	// Managers: publish a release of a tool, or edit one (docs/scope/tools.md).
	//   <ReleaseDialog bind:this={dialog} limits={page.limits} onsaved={reload} />
	//   dialog.open(tool)             // a new release
	//   dialog.open(tool, release)    // edit
	import { api, type ToolInfo, type ToolRelease, type ToolsPage } from './api.ts';
	import MarkdownField from './MarkdownField.svelte';
	import Modal from './components/Modal.svelte';

	let { limits, onsaved }: { limits: ToolsPage['limits']; onsaved: () => void } = $props();

	let shown = $state(false);
	let tool = $state<ToolInfo | null>(null);
	let editing = $state<ToolRelease | null>(null);
	let version = $state('');
	let changelog = $state('');
	let important = $state(false);
	let announce = $state(true);
	let busy = $state(false);
	let error = $state<string | null>(null);

	export function open(t: ToolInfo, release: ToolRelease | null = null) {
		tool = t;
		editing = release;
		version = release?.version ?? '';
		changelog = release?.changelog ?? '';
		important = release?.important ?? false;
		announce = true;
		error = null;
		shown = true;
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!tool) return;
		busy = true;
		error = null;
		try {
			if (editing) await api.updateToolRelease(editing.id, { version, changelog, important });
			else await api.createToolRelease(tool.id, { version, changelog, important, announce });
			shown = false;
			onsaved();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<Modal bind:open={shown} dismissable={false}
	title={editing ? `Edit ${tool?.name} ${editing.version}` : `New release of ${tool?.name ?? ''}`}
	class="release-dialog sm:max-w-2xl">
	<form class="stack" onsubmit={submit}>
		<div class="field">
			<label for="release-version">Version</label>
			<input id="release-version" bind:value={version} maxlength={limits.version} required
				placeholder="2.4.0" />
		</div>
		<MarkdownField id="release-changelog" label="Changes" bind:value={changelog}
			maxlength={limits.changelog} rows={8} required />
		<label class="inline">
			<input type="checkbox" bind:checked={important} />
			Important: members who haven't updated see it highlighted on Tools
		</label>
		{#if !editing}
			<label class="inline">
				<input type="checkbox" bind:checked={announce} />
				Announce it (extensions that post to the group's chat skip it when this is off)
			</label>
			<p class="muted note">
				Members who confirmed an earlier version will need to confirm this one.
			</p>
		{/if}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<div class="row-end">
			<button type="button" class="secondary" onclick={() => (shown = false)}>Cancel</button>
			<button type="submit" disabled={busy || !version.trim() || !changelog.trim()}
				>{editing ? 'Save' : 'Publish'}</button>
		</div>
	</form>
</Modal>

<style>
	@layer components {
		input:not([type='checkbox']) {
			width: 100%;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		.note {
			margin: 0;
			font-size: var(--text-sm);
		}
	}
</style>
