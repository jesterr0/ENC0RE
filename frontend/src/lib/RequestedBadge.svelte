<!-- Marks a unit with an open tracker request; the source, count and reward are its
	tooltip (docs/scope/request-sources.md). -->
<script lang="ts">
	import type { RequestedInfo } from './api.ts';
	import { requestedTitle } from './requests.ts';

	let { request }: { request: RequestedInfo } = $props();
	const title = $derived(requestedTitle(request));
</script>

<span class="requested-badge" {title}>Requested<span class="visually-hidden">: {title}</span></span>

<style>
	@layer components {
		.requested-badge {
			display: inline-block;
			padding: 0 0.45rem;
			border: 1px solid var(--accent);
			border-radius: 999px;
			color: var(--accent);
			font-size: var(--text-xs);
			font-weight: 600;
			white-space: nowrap;
		}
	}
</style>
