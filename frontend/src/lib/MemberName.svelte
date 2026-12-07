<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// A member's username with their avatar in front (or their initial), then the
	// icons of their labels. The first label (by position) that "colours the name"
	// colours it. Stable hooks for custom CSS: .member-name with
	// data-labels="<slug> <slug>", .member-name-icon with data-label="<slug>".
	import Avatar from './Avatar.svelte';
	import { avatarFor } from './avatars.svelte.ts';
	import { LABEL_ICONS } from './labelIcons.ts';
	import { labelsFor } from './labels.svelte.ts';

	let { name, size = 18 }: { name: string; size?: number } = $props();
	const labels = $derived(labelsFor(name));
	const color = $derived(labels.find((l) => l.colors_name)?.color);
	const iconed = $derived(labels.filter((l) => l.icon && LABEL_ICONS[l.icon]));
</script>

<span class="member-name" data-labels={labels.length ? labels.map((l) => l.slug).join(' ') : undefined}
	><Avatar url={avatarFor(name)} {name} {size} /><span class="member-name-text" style:color>{name}</span
	>{#each iconed as label (label.id)}{@const Icon = LABEL_ICONS[label.icon!]}<Hint text={label.name}><span
			class="member-name-icon" data-label={label.slug} style:color={label.color}
			role="img" aria-label={label.name}><Icon size="0.95em" aria-hidden="true" /></span></Hint
		>{/each}</span>

<style>
	@layer components {
		.member-name {
			display: inline-flex;
			align-items: center;
			gap: 0.3em;
			vertical-align: bottom;
			max-inline-size: 100%;
		}
		.member-name-text {
			overflow: hidden;
			text-overflow: ellipsis;
		}
		.member-name-icon {
			display: inline-flex;
			flex: none;
		}
	}
</style>
