<script lang="ts">
	// A member's username with their avatar in front (or their initial).
	// Stable hook for custom CSS: .member-name.
	import Avatar from './Avatar.svelte';
	import { avatarFor } from './avatars.svelte.ts';

	let { name, size = 18 }: { name: string; size?: number } = $props();
</script>

<span class="member-name"><Avatar url={avatarFor(name)} {name} {size} /><span>{name}</span></span>

<style>
	.member-name {
		display: inline-flex;
		align-items: center;
		gap: 0.3em;
		vertical-align: bottom;
		max-inline-size: 100%;
	}
	.member-name > span {
		overflow: hidden;
		text-overflow: ellipsis;
	}
</style>
