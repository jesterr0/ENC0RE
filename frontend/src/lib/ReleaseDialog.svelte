<script lang="ts">
	// Managers: publish a release of a tool, or edit one (docs/scope/tools.md).
	//   <ReleaseDialog bind:this={dialog} limits={page.limits} onsaved={reload} />
	//   dialog.open(tool)             // a new release
	//   dialog.open(tool, release)    // edit
	import { api, type ToolFile, type ToolInfo, type ToolRelease, type ToolsPage } from './api.ts';
	import MarkdownField from './MarkdownField.svelte';
	import Modal from './components/Modal.svelte';
	import { fileSize } from './format.ts';

	let { limits, onsaved }: { limits: ToolsPage['limits']; onsaved: () => void } = $props();

	let shown = $state(false);
	let tool = $state<ToolInfo | null>(null);
	let editing = $state<ToolRelease | null>(null);
	let version = $state('');
	let changelog = $state('');
	let important = $state(false);
	let announce = $state(true);
	let busy = $state(false);
	let files = $state<ToolFile[]>([]);
	let uploading = $state<string | null>(null);
	let error = $state<string | null>(null);

	export function open(t: ToolInfo, release: ToolRelease | null = null) {
		tool = t;
		editing = release;
		version = release?.version ?? '';
		changelog = release?.changelog ?? '';
		important = release?.important ?? false;
		announce = true;
		files = [...(release?.files ?? [])];
		uploading = null;
		error = null;
		shown = true;
	}

	async function upload(input: HTMLInputElement) {
		const chosen = [...(input.files ?? [])];
		input.value = '';
		if (!tool || !chosen.length) return;
		error = null;
		try {
			for (const file of chosen) {
				if (file.size > limits.file_bytes)
					throw new Error(`${file.name} is larger than ${fileSize(limits.file_bytes)}.`);
				uploading = file.name;
				const added = await api.uploadToolFile(tool.id, file);
				files.push(added);
				// A plugin says which version it is.
				if (added.plugin && !version.trim()) version = added.plugin.version;
			}
		} catch (e) {
			error = (e as Error).message;
		} finally {
			uploading = null;
		}
	}

	function removeFile(file: ToolFile) {
		files = files.filter((f) => f.id !== file.id);
		// A published file stays until this is saved; an upload can go now.
		if (!editing?.files.some((f) => f.id === file.id)) api.discardToolFile(file.id).catch(() => {});
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!tool) return;
		busy = true;
		error = null;
		const file_ids = files.map((f) => f.id);
		try {
			if (editing) await api.updateToolRelease(editing.id, { version, changelog, important, file_ids });
			else await api.createToolRelease(tool.id, { version, changelog, important, announce, file_ids });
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
		<div class="field">
			<label for="release-files">Files</label>
			{#if files.length}
				<ul class="files">
					{#each files as file (file.id)}
						<li>
							<span class="file-name">{file.name}</span>
							<span class="muted">
								{fileSize(file.size)}{#if file.plugin}{` · ${file.plugin.app} plugin ${file.plugin.id} ${file.plugin.version}${file.plugin.platform ? ` for ${file.plugin.platform}` : ''}`}{/if}
							</span>
							<button type="button" class="secondary small" onclick={() => removeFile(file)}
								aria-label={`Remove ${file.name}`}>Remove</button>
						</li>
					{/each}
				</ul>
			{/if}
			<input id="release-files" type="file" multiple disabled={!!uploading || files.length >= limits.files}
				aria-describedby="release-files-help" onchange={(e) => upload(e.currentTarget)} />
			<p class="muted note" id="release-files-help" role="status">
				{uploading
					? `Uploading ${uploading}…`
					: 'Optional. Members download them here. A ZIP with a plugin is also offered in the app it is for.'}
			</p>
		</div>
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
			<button type="submit" disabled={busy || !!uploading || !version.trim() || !changelog.trim()}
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
		.files {
			display: grid;
			gap: 0.4rem;
			margin: 0 0 0.5rem;
			padding: 0;
			list-style: none;
			font-size: var(--text-sm);
		}
		.files li {
			display: flex;
			flex-wrap: wrap;
			gap: 0.25rem 0.6rem;
			align-items: center;
		}
		.file-name {
			overflow-wrap: anywhere;
		}
		.note {
			margin: 0;
			font-size: var(--text-sm);
		}
	}
</style>
