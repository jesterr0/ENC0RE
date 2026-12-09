<script lang="ts">
	// A row of suggested titles on the home page: the first few of what the
	// Suggestions page lists, as posters. Hidden when there are none or when
	// Suggestions is hidden from members. Stable hooks: .home-suggestions.
	import { api } from '#lib/api.ts';
	import Poster from '#lib/Poster.svelte';
	import { groupWork, suggestionLabel, type WorkGroup } from '#lib/work.ts';
	import { navShown } from './nav.ts';

	const COUNT = 6;
	let groups = $state<WorkGroup[]>([]);
	let shownType = $state<'movie' | 'tv'>('movie');

	$effect(() => {
		groups = [];
		if (!navShown('suggestions')) return;
		let cancelled = false;
		(async () => {
			const group = await api.cachedGroup();
			for (const [scope, mediaType] of [['movie', 'movie'], ['season', 'tv']] as const) {
				if (cancelled || !group.scopes.includes(scope)) continue;
				const query = new URLSearchParams({ media_type: mediaType, page_size: String(COUNT) });
				if (mediaType === 'tv') query.set('group', 'series');
				const result = await api.suggestions(query);
				if (!cancelled && result.items.length) {
					shownType = mediaType;
					groups = groupWork(result.items, mediaType);
					return;
				}
			}
		})().catch(() => {});
		return () => {
			cancelled = true;
		};
	});

</script>

{#if groups.length}
	<section class="home-suggestions card grid gap-3" aria-labelledby="home-suggestions-heading">
		<div class="flex items-baseline justify-between gap-3">
			<h2 id="home-suggestions-heading" class="m-0 text-(length:--text-base)">Suggestions</h2>
			<a href={`/suggestions?media_type=${shownType}`}>More suggestions</a>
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
						<span class="text-(length:--text-xs) text-(--subtle)">{suggestionLabel(head)}</span>
					</a>
				</li>
			{/each}
		</ul>
	</section>
{/if}
