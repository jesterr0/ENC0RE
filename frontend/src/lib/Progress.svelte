<script lang="ts">
	// A checklist's progress: a bar with "3 of 8 done". Stable hook for custom CSS:
	// .app-progress, its .bar and .fill.
	let { done, total, label }: { done: number; total: number; label: string } = $props();
	const percent = $derived(total ? Math.round((done / total) * 100) : 0);
</script>

<div class="app-progress">
	<div class="bar" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={total}
		aria-valuenow={done} aria-valuetext={`${done} of ${total} done`}>
		<div class="fill" style:inline-size={`${percent}%`}></div>
	</div>
	<span class="count">{done} of {total} done</span>
</div>

<style>
	@layer components {
		.app-progress {
			display: flex;
			align-items: center;
			gap: var(--space-2);
			min-inline-size: 0;
		}

		.bar {
			flex: 1;
			block-size: 0.5rem;
			overflow: hidden;
			border-radius: 999px;
			background: var(--row);
			box-shadow: inset 0 0 0 1px var(--border);
		}

		.fill {
			block-size: 100%;
			border-radius: inherit;
			background: var(--accent);
			transition: inline-size 300ms ease-out;
		}

		.count {
			flex: none;
			font-size: var(--text-sm);
			color: var(--muted);
			font-variant-numeric: tabular-nums;
		}

		@media (prefers-reduced-motion: reduce) {
			.fill {
				transition: none;
			}
		}
	}
</style>
