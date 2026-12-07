<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// Forum search: posts whose text matches, or a topic's first post when its
	// title does. ?q= and ?page= live in the URL.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type ForumSearch } from '#lib/api.ts';
	import MemberName from '#lib/MemberName.svelte';
	import Pager from '#lib/Pager.svelte';
	import { ago, dateTime } from '#lib/format.ts';

	const query = $derived(page.url.searchParams.get('q') ?? '');
	const pageNo = $derived(Math.max(1, Number(page.url.searchParams.get('page')) || 1));
	let q = $state(page.url.searchParams.get('q') ?? '');
	let data = $state<ForumSearch | null>(null);
	let error = $state<string | null>(null);

	$effect(() => {
		const current = query;
		data = null;
		if (!current.trim()) return;
		api.forumSearch(current, pageNo).then(
			(r) => {
				data = r;
				error = null;
			},
			(e) => (error = (e as Error).message)
		);
	});

	function search(event: SubmitEvent) {
		event.preventDefault();
		goto(`/forum/search?q=${encodeURIComponent(q.trim())}`);
	}
</script>

<main class="stack forum-search-page">
	<nav class="crumbs subtle" aria-label="Breadcrumb"><a href="/forum">Forum</a></nav>
	<h1>Search the forum</h1>
	<form class="search" role="search" onsubmit={search}>
		<label for="forum-search-q" class="visually-hidden">Search the forum</label>
		<input id="forum-search-q" type="search" bind:value={q} maxlength="200" placeholder="Search topics and posts" />
		<button type="submit" class="secondary">Search</button>
	</form>
	<p class="subtle hint">Words must all appear; "quoted phrases" and -excluded words work too.</p>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if query.trim() && !data && !error}
		<p class="muted">Searching…</p>
	{:else if data}
		<p class="muted" role="status">{data.total} result{data.total === 1 ? '' : 's'}</p>
		<ol class="results">
			{#each data.results as hit (hit.post_id)}
				<li class="card forum-search-hit">
					<a class="hit-title" href={`/forum/${hit.category_slug}/${hit.topic_id}?post=${hit.post_id}#post-${hit.post_id}`}
						>{hit.topic_title}</a>
					<p class="subtle meta">
						{hit.category_name}
						{#if hit.author}· <MemberName name={hit.author} size={16} />{/if}
						· <Hint text={dateTime(hit.created_at)}><time datetime={hit.created_at}>{ago(hit.created_at)}</time></Hint>
					</p>
					<p class="snippet">{@html hit.snippet_html}</p>
				</li>
			{/each}
		</ol>
		<Pager page={data.page} pages={data.pages}
			href={(n) => `?q=${encodeURIComponent(query)}&page=${n}`} label="Result pages" />
	{/if}
</main>

<style>
	@layer components {
		h1,
		p {
			margin: 0;
		}
		.search,
		.meta {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem 0.6rem;
			align-items: center;
		}
		.search input {
			flex: 1;
			min-inline-size: 14rem;
		}
		.hint,
		.meta {
			font-size: var(--text-sm);
		}
		.results {
			display: grid;
			gap: 0.6rem;
			margin: 0;
			padding: 0;
			list-style: none;
		}
		.forum-search-hit {
			display: grid;
			gap: 0.3rem;
		}
		.hit-title {
			font-weight: 600;
		}
		.snippet {
			overflow-wrap: anywhere;
		}
		.snippet :global(mark) {
			padding: 0 0.1em;
			border-radius: 2px;
		}
	}
</style>
