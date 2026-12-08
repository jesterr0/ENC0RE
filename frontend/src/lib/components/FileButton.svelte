<script lang="ts">
	// A button that opens the file picker, in place of <input type="file">. The
	// browser draws that one itself ("Browse…", "No file selected"), in its own
	// size and language, which no stylesheet can bring in line with the other
	// controls. This is an ordinary secondary button.
	//   <label id="logo-label" for="logo-file">Logo</label>
	//   <FileButton id="logo-file" labelledby="logo-label" label="Choose logo…"
	//     accept="image/png" onfile={(file) => upload(file)} />
	// The label element opens the picker too, and its text is read before the
	// button's own. onfile gets the chosen file and the picker is emptied at
	// once, so choosing the same file again fires it again.
	// Stable hook for custom CSS: .file-button.
	import type { Snippet } from 'svelte';
	import type { HTMLButtonAttributes } from 'svelte/elements';

	let {
		id,
		label = 'Choose file…',
		labelledby,
		children,
		accept,
		disabled = false,
		onfile,
		class: className,
		...rest
	}: {
		id: string;
		label?: string;
		labelledby?: string;
		children?: Snippet;
		accept?: string;
		disabled?: boolean;
		onfile: (file: File) => void;
		class?: string;
	} & Pick<HTMLButtonAttributes, 'aria-describedby' | 'title'> = $props();

	let input: HTMLInputElement;

	function pick() {
		const file = input.files?.[0];
		input.value = '';
		if (file) onfile(file);
	}
</script>

<input bind:this={input} type="file" {accept} hidden tabindex="-1" onchange={pick} />
<button
	type="button"
	{id}
	class={['file-button', 'secondary', className]}
	{disabled}
	aria-label={children ? label : undefined}
	aria-labelledby={labelledby ? `${labelledby} ${id}` : undefined}
	onclick={() => input.click()}
	{...rest}>{#if children}{@render children()}{:else}{label}{/if}</button
>

<style>
	@layer components {
		.file-button {
			min-block-size: var(--control-height);
			/* Not stretched across a grid column. */
			justify-self: start;
		}
	}
</style>
