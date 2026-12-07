<script lang="ts">
	// A member's avatar, or their initial on a tinted circle when there is none.
	// Decorative next to a visible username, so the image has empty alt text.
	let { url, name, size = 28 }: { url: string | null | undefined; name: string; size?: number } = $props();
</script>

{#if url}
	<img class="avatar" src={url} alt="" width={size} height={size} loading="lazy" decoding="async"
		style:--avatar-size={`${size}px`} />
{:else}
	<span class="avatar avatar-initial" aria-hidden="true" style:--avatar-size={`${size}px`}
		>{name.slice(0, 1).toUpperCase()}</span>
{/if}

<style>
	@layer components {
		.avatar {
			inline-size: var(--avatar-size);
			block-size: var(--avatar-size);
			flex: none;
			border-radius: 50%;
			object-fit: cover;
			vertical-align: middle;
		}
		.avatar-initial {
			display: inline-grid;
			place-items: center;
			background: color-mix(in srgb, var(--accent) 22%, var(--surface));
			color: var(--text);
			font-size: calc(var(--avatar-size) * 0.45);
			font-weight: 650;
			line-height: 1;
		}
	}
</style>
