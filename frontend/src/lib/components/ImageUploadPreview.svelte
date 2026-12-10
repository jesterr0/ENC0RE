<script lang="ts">
	import { Image, Pencil, Plus } from '@lucide/svelte';
	import FileButton from './FileButton.svelte';

	let { kind, url, accept, onfile, compact = false }: {
		kind: 'avatar' | 'logo' | 'favicon' | 'background';
		url: string | null | undefined;
		accept: string;
		onfile: (file: File) => void;
		compact?: boolean;
	} = $props();

	const action = $derived(url ? `Change ${kind}` : `Add ${kind}`);
</script>

<div class="image-preview" class:compact class:favicon={kind === 'favicon'}>
	<div class="image-frame">
		{#if url}
			<img src={url} alt={`Current ${kind}`} />
		{:else}
			<span role="img" aria-label={`No ${kind} uploaded`}><Image size={compact ? 24 : 34} aria-hidden="true" /></span>
		{/if}
	</div>
	<FileButton id={`${kind}-file`} class="image-edit" label={action} title={action}
		{accept} aria-describedby={`${kind}-hint`} {onfile}>
		{#if url}
			<Pencil size={18} aria-hidden="true" />
		{:else}
			<Plus size={20} aria-hidden="true" />
		{/if}
	</FileButton>
</div>

<style>
	@layer components {
		.image-preview {
			position: relative;
			inline-size: 8rem;
			margin-block: 0.25rem;
		}
		.image-frame {
			display: grid;
			place-items: center;
			grid-template: minmax(0, 1fr) / minmax(0, 1fr);
			aspect-ratio: 1;
			border: 2px solid var(--accent);
			border-radius: 1.25rem;
			color: var(--accent);
		}
		.image-frame img {
			inline-size: 100%;
			block-size: 100%;
			min-block-size: 0;
			padding: 0.45rem;
			border-radius: inherit;
			object-fit: contain;
		}
		.image-preview :global(.image-edit) {
			position: absolute;
			inset-inline-end: -0.25rem;
			inset-block-end: -0.25rem;
			display: grid;
			place-items: center;
			inline-size: 2.25rem;
			block-size: 2.25rem;
			padding: 0;
		}
		.image-preview.compact {
			inline-size: 4.5rem;
		}
	}
</style>
