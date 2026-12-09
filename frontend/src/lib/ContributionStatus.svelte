<script lang="ts">
	// A member's contribution status as a short badge. Stable hook: .contribution-status.
	import type { ContributionStatus } from './api.ts';

	let { status }: { status: ContributionStatus } = $props();
	const LABELS: Record<ContributionStatus, string> = {
		on_track: 'On track',
		at_risk: 'At risk',
		below: 'Below minimum',
		new: 'New'
	};
</script>

<span class="contribution-status status-{status}">{LABELS[status]}</span>

<style>
	@layer components {
		.contribution-status {
			display: inline-block;
			padding: 0.05rem 0.5rem;
			border-radius: 999px;
			font-size: var(--text-sm);
			font-weight: 600;
			border: 1px solid currentColor;
		}
		.status-on_track {
			color: var(--accent);
		}
		.status-at_risk {
			/* --warning is not a palette token; site CSS may still set it. The fallback
			   is amber tuned per scheme: the old #b8860b was 2.9-3.3:1 on the light
			   surfaces, under AA for text this size. */
			color: var(--warning, light-dark(#8a6200, #e0b341));
		}
		.status-below {
			color: var(--danger);
		}
		.status-new {
			color: var(--muted);
		}
	}
</style>
