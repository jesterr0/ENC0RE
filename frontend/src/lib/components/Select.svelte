<script lang="ts" module>
	export interface SelectOption<T extends string = string> {
		value: T;
		label: string;
		disabled?: boolean;
	}
</script>

<script lang="ts" generics="T extends string">
	// A drop-down list: shadcn-svelte's Select behind a native-select-like API.
	//   <Select name="genre" value={...} options={...} />        inside a form (a hidden input carries it)
	//   <Select bind:value={x} options={...} />                   two-way
	//   <Select value={x} onchange={(v) => ...} options={...} />  controlled
	// Values are strings, and '' is an ordinary value ("Any", "Site default"):
	// bits-ui treats '' as "nothing selected", so it is mapped to a sentinel inside.
	// Stable hooks for custom CSS: .app-select (the button), .app-select-menu (the list).
	import * as Select from '#lib/components/ui/select/index.ts';
	import { cn } from '#lib/utils.ts';
	import type { HTMLButtonAttributes } from 'svelte/elements';

	const EMPTY = '__empty__';

	let {
		value = $bindable('' as T),
		options,
		name,
		id,
		disabled = false,
		onchange,
		class: className,
		...rest
	}: {
		value?: T;
		options: SelectOption<T>[];
		name?: string;
		id?: string;
		disabled?: boolean;
		onchange?: (value: T) => void;
		class?: string;
	} & Pick<HTMLButtonAttributes, 'aria-label' | 'aria-describedby' | 'aria-invalid' | 'title'> = $props();

	const inner = (v: string) => (v === '' ? EMPTY : v);
	const outer = (v: string) => (v === EMPTY ? '' : v) as T;
	const label = $derived(options.find((o) => o.value === value)?.label ?? '');
</script>

<Select.Root
	type="single"
	{disabled}
	bind:value={() => inner(value), (v) => (value = outer(v))}
	onValueChange={(v) => onchange?.(outer(v))}
>
	<Select.Trigger {id} class={cn('app-select min-w-28 max-w-full bg-(--input) hover:bg-(--row) dark:bg-(--input) dark:hover:bg-(--row)', className)} {...rest}>
		<span data-slot="select-value">{label}</span>
	</Select.Trigger>
	<Select.Content class="app-select-menu">
		{#each options as option (option.value)}
			<Select.Item value={inner(option.value)} label={option.label} disabled={option.disabled} />
		{/each}
	</Select.Content>
</Select.Root>
{#if name}<input type="hidden" {name} {value} />{/if}
