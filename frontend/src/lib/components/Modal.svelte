<script lang="ts">
	// A modal dialog: shadcn-svelte's Dialog with our defaults.
	//   <Modal bind:open title="Release this claim?" onclosed={() => (action = null)}>…</Modal>
	// - Focus starts on the element marked data-autofocus (the safe button of a
	//   destructive confirm), else on the first focusable element.
	// - dismissable={false}: a click outside does not close it (forms with typed
	//   input); Escape and the close button always do.
	// - onclosed runs after the closing animation, so content can be cleared then.
	// Stable hooks for custom CSS: .app-dialog, .app-dialog-title.
	import * as Dialog from '#lib/components/ui/dialog/index.ts';
	import { cn } from '#lib/utils.ts';
	import type { Snippet } from 'svelte';

	let {
		open = $bindable(false),
		title,
		dismissable = true,
		onclosed,
		class: className,
		children
	}: {
		open?: boolean;
		title: string;
		dismissable?: boolean;
		onclosed?: () => void;
		class?: string;
		children: Snippet;
	} = $props();

	let content = $state<HTMLElement | null>(null);

	function focusStart(event: Event) {
		const target = content?.querySelector<HTMLElement>('[data-autofocus]');
		if (target) {
			event.preventDefault();
			target.focus();
		}
	}
</script>

<Dialog.Root bind:open onOpenChangeComplete={(isOpen) => !isOpen && onclosed?.()}>
	<Dialog.Content
		bind:ref={content}
		class={cn('app-dialog grid-cols-1 content-start gap-3 max-h-[calc(100dvh_-_1.5rem)] overflow-y-auto overscroll-contain p-4 text-base sm:max-w-lg sm:p-5', className)}
		interactOutsideBehavior={dismissable ? 'close' : 'ignore'}
		onOpenAutoFocus={focusStart}
	>
		<Dialog.Title level={1} class="app-dialog-title pe-8 wrap-anywhere text-xl leading-tight font-semibold">{title}</Dialog.Title>
		{@render children()}
	</Dialog.Content>
</Dialog.Root>
