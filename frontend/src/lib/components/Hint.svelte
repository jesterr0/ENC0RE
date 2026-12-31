<script lang="ts">
	// A hover hint in the shadcn tooltip, used everywhere instead of the browser's
	// `title` attribute. Two forms:
	//
	//   <Hint text="Two-factor login"><abbr>2FA</abbr></Hint>      wraps in a <span>
	//   <Hint text="Copy">{#snippet trigger(props)}<button {...props}>…</button>{/snippet}</Hint>
	//
	// The first is for plain text (dates, badges): it stays out of the Tab order,
	// as `title` did. The second puts the trigger's props on your own element, so a
	// button or link shows the hint on keyboard focus too. An empty `text` renders
	// the content without a tooltip. A Tooltip.Provider in +layout.svelte covers it.
	import type { Snippet } from 'svelte';
	import type { ClassValue } from 'svelte/elements';
	import * as Tooltip from '#lib/components/ui/tooltip/index.ts';

	let {
		text,
		class: className,
		side = 'top',
		trigger,
		children,
		...rest
	}: {
		text: string | null | undefined;
		class?: ClassValue;
		side?: 'top' | 'bottom' | 'left' | 'right';
		trigger?: Snippet<[Record<string, unknown>]>;
		children?: Snippet;
		[attr: string]: unknown;
	} = $props();
</script>

{#if !text}
	{#if trigger}{@render trigger({})}{:else}<span class={className} {...rest}>{@render children?.()}</span>{/if}
{:else}
	<Tooltip.Root>
		<Tooltip.Trigger tabindex={trigger ? 0 : -1}>
			{#snippet child({ props })}
				{#if trigger}
					{@render trigger(props)}
				{:else}
					<span {...rest} {...props} class={[props.class as ClassValue, className]}>{@render children?.()}</span>
				{/if}
			{/snippet}
		</Tooltip.Trigger>
		<Tooltip.Content {side} class="whitespace-pre-line wrap-anywhere">{text}</Tooltip.Content>
	</Tooltip.Root>
{/if}
