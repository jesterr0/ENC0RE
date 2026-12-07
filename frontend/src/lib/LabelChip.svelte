<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// A member label as a chip: icon and name on the label's colour.
	// Stable hook for custom CSS: .member-label with data-label="<slug>".
	import type { MemberLabel } from './api.ts';
	import { LABEL_ICONS } from './labelIcons.ts';
	import { chipText } from './labels.svelte.ts';

	let { label }: { label: Pick<MemberLabel, 'slug' | 'name' | 'color' | 'icon' | 'visible'> } = $props();
	const Icon = $derived(label.icon ? LABEL_ICONS[label.icon] : null);
</script>

<Hint text={label.visible ? undefined : 'Only managers see this label'}
	><span class="member-label" data-label={label.slug} style:--label-color={label.color}
	style:--label-text={chipText(label.color)}
	>{#if Icon}<Icon size="0.95em" aria-hidden="true" />{/if}<span>{label.name}</span></span></Hint>

<style>
	@layer components {
		.member-label {
			display: inline-flex;
			align-items: center;
			gap: 0.25em;
			padding: 0.05rem 0.5rem;
			border-radius: 999px;
			background: var(--label-color);
			color: var(--label-text);
			font-size: var(--text-xs);
			font-weight: 600;
			line-height: 1.5;
			white-space: nowrap;
		}
	}
</style>
