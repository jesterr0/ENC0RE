<script lang="ts">
	import { timestampDate } from '#lib/format.ts';
	// Settings → Blocked titles (docs/scope/blocked-titles.md): every block on new
	// claims, newest first, with edit and unblock. Blocking starts on a title page.
	import { api, type BlockRow } from './api.ts';
	import BlockDialog from './BlockDialog.svelte';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';

	const PAGE_SIZE = 25;
	const feedback = new Feedback();
	let rows = $state<BlockRow[]>([]);
	let total = $state(0);
	let pageNumber = $state(1);
	let loaded = $state(false);
	let dialog: BlockDialog;

	async function reload() {
		const page = await api.blocks(pageNumber, PAGE_SIZE);
		// Unblocking the last row of the last page: step back a page.
		if (page.items.length === 0 && pageNumber > 1) {
			pageNumber -= 1;
			return reload();
		}
		rows = page.items;
		total = page.total;
		loaded = true;
	}

	$effect(() => {
		reload().catch((e) => feedback.show('error', (e as Error).message));
	});

	const pages = $derived(Math.max(1, Math.ceil(total / PAGE_SIZE)));
	const scope = (r: BlockRow) =>
		r.season_number === null
			? r.media_type === 'movie'
				? 'Movie'
				: 'Whole series'
			: r.season_number === 0
				? 'Specials'
				: `Season ${r.season_number}`;
	const name = (r: BlockRow) => r.title ?? `TMDB ${r.tmdb_id}`;

	function edit(r: BlockRow) {
		dialog.open({
			media_type: r.media_type,
			tmdb_id: r.tmdb_id,
			title: name(r),
			seasons: [],
			season_number: r.season_number,
			reason: r.reason,
			editing: true
		});
	}

	async function saved() {
		await feedback.run(reload, 'Saved.', 'blocks');
	}

	async function unblock(r: BlockRow) {
		await feedback.run(
			async () => {
				await api.deleteBlock(r.id);
				await reload();
			},
			`Unblocked ${name(r)}, ${scope(r).toLowerCase()}.`,
			'blocks'
		);
	}

	async function goto(n: number) {
		pageNumber = n;
		await feedback.run(reload, null, 'blocks');
	}
</script>

<section class="card stack" aria-labelledby="blocks-heading" {@attach feedback.track}>
	<h2 id="blocks-heading">Blocked titles</h2>
	<p class="muted">
		Members can't claim a blocked title or season, and it is left out of Suggestions. Active claims stay, and
		releases are still recorded. Block a title from its page; members see the reason.
	</p>
	<div class="stack" data-feedback="blocks">
		{#if !loaded}
			<p class="muted">Loading…</p>
		{:else if rows.length === 0}
			<p class="muted">Nothing is blocked.</p>
		{:else}
			<!-- Focusable so keyboard users can scroll a wide table (responsive-table guide). -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="blocks-heading">
				<table>
					<thead>
						<tr>
							<th scope="col">Title</th>
							<th scope="col">Scope</th>
							<th scope="col">Reason</th>
							<th scope="col">Blocked</th>
							<th scope="col">Active claims</th>
							<th scope="col"><span class="visually-hidden">Actions</span></th>
						</tr>
					</thead>
					<tbody>
						{#each rows as r (r.id)}
							<tr>
								<th scope="row"><a href={`/title/${r.media_type}/${r.tmdb_id}`}>{name(r)}</a></th>
								<td>{scope(r)}</td>
								<td class="reason">{r.reason}</td>
								<td>
									{timestampDate(r.blocked_at)}{#if r.blocked_by}<span class="muted"
											>{' '}by {r.blocked_by}</span
										>{/if}
								</td>
								<td>{r.active_claims}</td>
								<td class="actions">
									<button type="button" class="small secondary" aria-label={`Edit the block on ${name(r)}`}
										onclick={() => edit(r)}>Edit</button>
									<button type="button" class="small secondary" aria-label={`Unblock ${name(r)}`}
										onclick={() => unblock(r)}>Unblock</button>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			{#if pages > 1}
				<nav class="pager" aria-label="Blocked titles pages">
					<button class="secondary" disabled={pageNumber <= 1} onclick={() => goto(pageNumber - 1)}>Previous</button>
					<span class="muted">Page {pageNumber} of {pages}</span>
					<button class="secondary" disabled={pageNumber >= pages} onclick={() => goto(pageNumber + 1)}>Next</button>
				</nav>
			{/if}
		{/if}
		<FeedbackLine {feedback} at="blocks" />
	</div>
	<FeedbackLine {feedback} />
</section>

<BlockDialog bind:this={dialog} onsaved={saved} />

<style>
	@layer components {
		.reason {
			max-width: 24rem;
			overflow-wrap: anywhere;
		}
		.actions {
			white-space: nowrap;
		}
		.actions button.small {
			padding: 0.1rem 0.5rem;
			font-size: var(--text-sm);
		}
		.actions button + button {
			margin-inline-start: var(--space-2);
		}
		.pager {
			display: flex;
			gap: var(--space-3);
			align-items: center;
		}
	}
</style>
