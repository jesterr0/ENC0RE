<script lang="ts">
	// A Markdown textarea with a Preview tab rendered by the server (enc0re.markdown),
	// so the preview is exactly what members will see.
	//   <MarkdownField id="tool-description" label="Description" bind:value={text} maxlength={10000} />
	import { api } from './api.ts';

	let {
		id,
		label,
		value = $bindable(''),
		maxlength,
		rows = 6,
		required = false,
		// The managers' Tools preview by default; the forum passes its own (any member).
		preview = api.previewMarkdown
	}: {
		id: string;
		label: string;
		value?: string;
		maxlength: number;
		rows?: number;
		required?: boolean;
		preview?: (text: string) => Promise<{ html: string }>;
	} = $props();

	let previewing = $state(false);
	let html = $state('');
	let error = $state<string | null>(null);

	async function showPreview() {
		previewing = true;
		error = null;
		html = '';
		try {
			html = (await preview(value)).html;
		} catch (e) {
			error = (e as Error).message;
		}
	}
</script>

<div class="field md-field">
	<div class="md-head">
		<label for={id}>{label}</label>
		<div class="md-tabs" role="group" aria-label={`${label}: write or preview`}>
			<button type="button" class="secondary small" aria-pressed={!previewing}
				onclick={() => (previewing = false)}>Write</button>
			<button type="button" class="secondary small" aria-pressed={previewing} onclick={showPreview}
				>Preview</button>
		</div>
	</div>
	<textarea {id} bind:value {maxlength} {rows} {required} hidden={previewing}
		aria-describedby={`${id}-hint`}></textarea>
	{#if previewing}
		<div class="markdown md-preview" aria-live="polite">
			{#if error}<p class="error">{error}</p>
			{:else if html}{@html html}
			{:else}<p class="muted">{value.trim() ? 'Loading…' : 'Nothing to preview.'}</p>{/if}
		</div>
	{/if}
	<p id={`${id}-hint`} class="subtle hint">
		Markdown: **bold**, *italic*, [links](https://…), lists, tables, `code`. No images; link to them.
		{value.trim().length} / {maxlength}
	</p>
</div>

<style>
	@layer components {
		.md-head {
			display: flex;
			align-items: end;
			justify-content: space-between;
			gap: 0.5rem;
		}
		.md-tabs {
			display: flex;
			gap: 0.25rem;
		}
		.md-tabs button[aria-pressed='true'] {
			border-color: var(--accent);
		}
		button.small {
			padding: 0.1rem 0.55rem;
			font-size: var(--text-xs);
		}
		textarea {
			width: 100%;
			resize: vertical;
			font-family: ui-monospace, monospace;
			/* Grows with the text where supported; elsewhere `rows` and the resize handle. */
			field-sizing: content;
			min-block-size: 6lh;
			max-block-size: 30lh;
		}
		.md-preview {
			min-block-size: 6rem;
			padding: 0.5rem 0.75rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
			background: var(--input);
		}
		.hint {
			margin: 0;
			font-size: var(--text-xs);
		}
	}
</style>
