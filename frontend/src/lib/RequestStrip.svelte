<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// The best open tracker requests on the home page (docs/scope/request-sources.md,
	// decision 4): the top five, highest reward first. A manager can hide it in
	// Settings → Requests; the Requests page has the whole list.
	import { api, type TrackerRequest } from './api.ts';
	import { ago, dateTime } from './format.ts';
	import MemberName from './MemberName.svelte';
	import { askText, reward } from './requests.ts';
	import { session } from './session.svelte.ts';

	let items = $state<TrackerRequest[]>([]);
	let total = $state(0);

	$effect(() => {
		items = [];
		if (!session.info?.requests_strip) return;
		api.requests(new URLSearchParams({ state: 'open', page_size: '5' })).then(
			(r) => {
				items = r.items;
				total = r.total;
			},
			() => {}
		);
	});
</script>

{#if items.length}
	<section class="card request-strip" aria-labelledby="request-strip-heading">
		<div class="head">
			<h2 id="request-strip-heading">Open requests</h2>
			<a href="/requests">All {total} open</a>
		</div>
		<ul role="list">
			{#each items as r (r.id)}
				{@const bounty = reward(r.reward_amount, r.reward_unit)}
				<li>
					<span class="what">
						{#if r.title && r.media_type}
							<a href={`/title/${r.media_type}/${r.tmdb_id}`}>{r.title}</a>
							<span class="muted">· {askText(r)}</span>
						{:else}
							{r.name}
						{/if}
					</span>
					<span class="meta subtle">
						{#if bounty}<strong>{bounty}</strong> ·{/if}
						<Hint text={dateTime(r.requested_at)}><time datetime={r.requested_at}>{ago(r.requested_at)}</time></Hint>
						{#if r.url}· <a href={r.url} rel="noopener noreferrer" target="_blank"
								>{r.source_label}<span class="visually-hidden"> (opens the tracker)</span></a
							>{/if}
						{#if r.claimed_by}· claimed by <MemberName name={r.claimed_by} />{/if}
					</span>
				</li>
			{/each}
		</ul>
	</section>
{/if}

<style>
	@layer components {
		.request-strip {
			display: grid;
			gap: 0.4rem;
			margin-block-end: 1rem;
			border-inline-start: 4px solid var(--accent);
		}
		.head {
			display: flex;
			align-items: baseline;
			justify-content: space-between;
			gap: 0.75rem;
		}
		h2 {
			margin: 0;
			font-size: var(--text-base);
		}
		ul {
			display: grid;
			gap: 0.3rem;
			margin: 0;
			padding: 0;
			list-style: none;
		}
		li {
			display: flex;
			flex-wrap: wrap;
			justify-content: space-between;
			gap: 0.2rem 1rem;
		}
		.meta {
			font-size: var(--text-sm);
		}
	}
</style>
