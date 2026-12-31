<script lang="ts">
	// One badge per release source, in the same order for every release: lit when
	// the source has seen the release, dim when it hasn't, struck through when the
	// source withdrew it. A seen badge links to the tracker when it has a URL, and
	// says what the tracker calls the release: every name, when it has several copies.
	// Stable hooks for custom CSS (docs/operating/theming.md): .seen-badges,
	// .seen-badge[data-source][data-state="seen|missing|withdrawn"].
	import Hint from '#lib/components/Hint.svelte';

	import type { SeenOn } from './api.ts';

	let { sources, seen }: { sources: { name: string; label: string }[]; seen: SeenOn[] } = $props();

	const badges = $derived(
		sources.map((s) => {
			const mine = seen.filter((x) => x.source === s.name);
			const live = mine.filter((x) => !x.withdrawn);
			const state = live.length ? 'seen' : mine.length ? 'withdrawn' : 'missing';
			const url = (live[0] ?? mine[0])?.url ?? null;
			const names = [...new Set((live.length ? live : mine).map((x) => x.name))];
			const called = names.length > 1 ? `:\n${names.join('\n')}` : `: ${names[0]}`;
			const title =
				state === 'missing' ? `Not on ${s.label}` : `${state === 'seen' ? 'Seen on' : 'Withdrawn from'} ${s.label}${called}`;
			return { ...s, state, url, title };
		})
	);
</script>

<span class="seen-badges">
	{#each badges as b (b.name)}
		<Hint text={b.title}>
			{#snippet trigger(props)}
				{#if b.url && b.state !== 'missing'}
					<a {...props} class="seen-badge" data-source={b.name} data-state={b.state} href={b.url}
						rel="noopener noreferrer" target="_blank">{b.label}<span class="visually-hidden"> ({b.title}, opens the tracker)</span></a>
				{:else}
					<span {...props} class="seen-badge" data-source={b.name} data-state={b.state}>{b.label}<span class="visually-hidden"> ({b.title})</span></span>
				{/if}
			{/snippet}
		</Hint>
	{/each}
</span>

<style>
	@layer components {
		.seen-badges {
			display: inline-flex;
			flex-wrap: wrap;
			gap: 0.3rem;
		}
		.seen-badge {
			font-size: var(--text-xs);
			font-weight: 700;
			letter-spacing: 0.03em;
			min-inline-size: 2.6rem;
			text-align: center;
			padding: 0.1rem 0.55rem;
			border: 1px solid var(--accent);
			border-radius: var(--radius-sm);
			background: color-mix(in srgb, var(--accent) 22%, transparent);
			color: var(--text);
			text-decoration: none;
			white-space: nowrap;
		}
		a.seen-badge:hover {
			background: color-mix(in srgb, var(--accent) 38%, transparent);
		}
		.seen-badge[data-state='missing'] {
			border-color: var(--border);
			background: transparent;
			color: var(--muted);
			font-weight: 500;
		}
		.seen-badge[data-state='withdrawn'] {
			border-style: dashed;
			text-decoration: line-through;
			color: var(--muted);
			background: transparent;
		}
	}
</style>
