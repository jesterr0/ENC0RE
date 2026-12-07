<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// News on the home page (docs/scope/forum.md, decision 3): the newest topics of
	// the forum's News categories, each dismissable. A dismissed one stays gone
	// and doesn't make room for an older one.
	import { api, type ForumNewsItem } from './api.ts';
	import { ago, dateTime } from './format.ts';
	import { session } from './session.svelte.ts';

	let items = $state<ForumNewsItem[]>([]);

	$effect(() => {
		items = [];
		if (!session.info?.forum_enabled) return;
		api.forumNews().then(
			(r) => (items = r.items),
			() => {}
		);
	});

	function dismiss(item: ForumNewsItem) {
		items = items.filter((i) => i !== item);
		api.dismissForumNews(item.topic_id).catch(() => {});
	}
</script>

{#if items.length}
	<section class="forum-news" aria-label="News">
		{#each items as item (item.topic_id)}
			<article class="card forum-news-item">
				<div class="head">
					<h2><a href={`/forum/${item.category.slug}/${item.topic_id}`}>{item.title}</a></h2>
					<button type="button" class="secondary small" onclick={() => dismiss(item)}
						aria-label={`Dismiss ${item.title}`}>Dismiss</button>
				</div>
				<p class="subtle meta">
					{item.category.name}{#if item.author}{` · ${item.author}`}{/if}
					{#if item.published_at}· <Hint text={dateTime(item.published_at)}><time datetime={item.published_at}
							>{ago(item.published_at)}</time></Hint>{/if}
				</p>
				<div class="markdown excerpt">{@html item.excerpt_html}</div>
			</article>
		{/each}
	</section>
{/if}

<style>
	@layer components {
		.forum-news {
			display: grid;
			gap: 0.5rem;
			margin-block-end: 1rem;
		}
		.forum-news-item {
			display: grid;
			gap: 0.3rem;
			border-inline-start: 4px solid var(--accent);
		}
		.head {
			display: flex;
			gap: 0.75rem;
			align-items: start;
			justify-content: space-between;
		}
		h2 {
			margin: 0;
			font-size: var(--text-base);
		}
		.meta {
			margin: 0;
			font-size: var(--text-sm);
		}
		.excerpt {
			display: -webkit-box;
			-webkit-box-orient: vertical;
			-webkit-line-clamp: 3;
			line-clamp: 3;
			overflow: hidden;
		}
		button.small {
			flex: none;
			padding: 0.1rem 0.55rem;
			font-size: var(--text-xs);
		}
	}
</style>
