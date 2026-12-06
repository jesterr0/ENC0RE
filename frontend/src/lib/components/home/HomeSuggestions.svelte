<script lang="ts">
	// A row of suggested titles on the home page: the first few of what the
	// Suggestions page lists, as posters. Hidden when there are none or when
	// Suggestions is hidden from members. Stable hooks: .home-suggestions.
	import { api, type BrowseItem } from '#lib/api.ts';
	import Poster from '#lib/Poster.svelte';
	import { groupWork, itemYear, yearRange, type WorkGroup } from '#lib/work.ts';
	import { navShown } from './nav.ts';

	const COUNT = 6;
	let groups = $state<WorkGroup[]>([]);

	$effect(() => {
		groups = [];
		if (!navShown('suggestions')) return;
		let cancelled = false;
		(async () => {
			const [variants, group] = await Promise.all([api.variants(), api.group()]);
			// The same defaults as the Suggestions page: the highest variant, TV before movies.
			const variant = variants.at(-1)?.key;
			if (!variant) return;
			const mediaType = group.scopes.includes('season') ? 'tv' : group.scopes.includes('movie') ? 'movie' : null;
			if (!mediaType) return;
			const query = new URLSearchParams({ media_type: mediaType, variant, page: '1', page_size: '24' });
			if (mediaType === 'tv') query.set('group', 'series');
			const result = await api.suggestions(query);
			if (!cancelled) groups = groupWork(result.items, mediaType).slice(0, COUNT);
		})().catch(() => {});
		return () => {
			cancelled = true;
		};
	});

	const label = (items: BrowseItem[]) =>
		items[0].media_type === 'tv' ? yearRange(items) : itemYear(items[0]);
</script>

{#if groups.length}
	<section class="home-suggestions card grid gap-3" aria-labelledby="home-suggestions-heading">
		<div class="flex items-baseline justify-between gap-3">
			<h2 id="home-suggestions-heading" class="m-0 text-(length:--text-base)">Suggestions</h2>
			<a href="/suggestions">More suggestions</a>
		</div>
		<ul class="m-0 grid list-none grid-cols-3 gap-3 p-0 sm:grid-cols-4 lg:grid-cols-6" role="list">
			{#each groups as group (group.key)}
				{@const head = group.items[0]}
				{@const title = head.title ?? `TMDb ${head.tmdb_id}`}
				<li class="min-w-0">
					<a
						class="grid gap-1.5 text-(--text) no-underline hover:underline"
						href={`/title/${head.media_type}/${head.tmdb_id}`}
					>
						<Poster path={head.poster_path} sizes="(max-width: 40rem) 30vw, 10rem" />
						<span class="truncate text-(length:--text-sm) font-semibold" {title}>{title}</span>
						<span class="text-(length:--text-xs) text-(--subtle)">{label(group.items)}</span>
					</a>
				</li>
			{/each}
		</ul>
	</section>
{/if}
