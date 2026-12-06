<script lang="ts" module>
	import { tv, type VariantProps } from "tailwind-variants";

	// A panel that slides in from one edge (shadcn-svelte's sheet, on bits-ui's dialog).
	export const sheetVariants = tv({
		base: "bg-popover text-popover-foreground data-open:animate-in data-closed:animate-out fixed z-50 flex flex-col gap-4 shadow-lg ring-1 ring-foreground/10 outline-none duration-200",
		variants: {
			side: {
				top: "data-closed:slide-out-to-top data-open:slide-in-from-top inset-x-0 top-0 h-auto",
				bottom: "data-closed:slide-out-to-bottom data-open:slide-in-from-bottom inset-x-0 bottom-0 h-auto",
				left: "data-closed:slide-out-to-left data-open:slide-in-from-left inset-y-0 left-0 h-full w-3/4 sm:max-w-sm",
				right: "data-closed:slide-out-to-right data-open:slide-in-from-right inset-y-0 right-0 h-full w-3/4 sm:max-w-sm"
			}
		},
		defaultVariants: { side: "right" }
	});

	export type Side = VariantProps<typeof sheetVariants>["side"];
</script>

<script lang="ts">
	import { Dialog as SheetPrimitive } from "bits-ui";
	import XIcon from "@lucide/svelte/icons/x";
	import type { Snippet } from "svelte";
	import { cn, type WithoutChildrenOrChild } from "#lib/utils.ts";

	let {
		ref = $bindable(null),
		class: className,
		side = "right",
		showCloseButton = true,
		children,
		...restProps
	}: WithoutChildrenOrChild<SheetPrimitive.ContentProps> & {
		side?: Side;
		showCloseButton?: boolean;
		children: Snippet;
	} = $props();
</script>

<SheetPrimitive.Portal>
	<SheetPrimitive.Overlay
		data-slot="sheet-overlay"
		class="data-open:animate-in data-closed:animate-out data-closed:fade-out-0 data-open:fade-in-0 fixed inset-0 z-50 bg-black/30 duration-200 supports-backdrop-filter:backdrop-blur-xs"
	/>
	<SheetPrimitive.Content
		bind:ref
		data-slot="sheet-content"
		class={cn(sheetVariants({ side }), className)}
		{...restProps}
	>
		{@render children?.()}
		{#if showCloseButton}
			<SheetPrimitive.Close
				data-slot="sheet-close"
				class="absolute top-3 right-3 grid size-8 cursor-pointer place-items-center rounded-lg text-(--muted) outline-none hover:bg-(--row) hover:text-(--text) focus-visible:ring-3 focus-visible:ring-ring/50"
			>
				<XIcon class="size-5" aria-hidden="true" />
				<span class="sr-only">Close</span>
			</SheetPrimitive.Close>
		{/if}
	</SheetPrimitive.Content>
</SheetPrimitive.Portal>
