<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// A title page's forum topics (docs/scope/forum.md, decision 5), and a link to
	// start one about this title. Shown only while the forum is on.
	import { api, type ForumTopicRow } from './api.ts';
	import MemberName from './MemberName.svelte';
	import { ago, dateTime } from './format.ts';
	import { topicHref } from './forum.ts';

	let { mediaType, tmdbId, title }: { mediaType: 'movie' | 'tv'; tmdbId: number; title: string } = $props();
	let topics = $state<ForumTopicRow[] | null>(null);

	$effect(() => {
		api.forumTitleTopics(mediaType, tmdbId).then(
			(r) => (topics = r.topics),
			() => (topics = [])
		);
	});

	function seasonLabel(season: number | null) {
		if (season === null) return '';
		return season === 0 ? 'Specials · ' : `Season ${season} · `;
	}

	const startHref = $derived(
		`/forum/new?media_type=${mediaType}&tmdb_id=${tmdbId}&title=${encodeURIComponent(title)}`
	);
</script>

<section class="title-discussion" aria-labelledby="discussion-heading">
	<div class="head">
		<h2 id="discussion-heading">Discussion</h2>
		<a href={startHref}>Start a topic</a>
	</div>
	{#if topics === null}
		<p class="muted">Loading…</p>
	{:else if !topics.length}
		<p class="muted">No topics about this title yet.</p>
	{:else}
		<ul>
			{#each topics as t (t.id)}
				<li>
					<a href={topicHref(t, t.unread ? 'unread=1' : '')}>{seasonLabel(t.link?.season ?? null)}{t.title}</a>
					{#if t.unread}<span class="forum-tag" data-tag="new">New</span>{/if}
					<span class="subtle">
						· {t.category.name} · {t.reply_count} repl{t.reply_count === 1 ? 'y' : 'ies'} ·
						{#if t.last_author}<MemberName name={t.last_author} size={16} />{/if}
						<Hint text={dateTime(t.last_post_at)}><time datetime={t.last_post_at}>{ago(t.last_post_at)}</time></Hint>
					</span>
				</li>
			{/each}
		</ul>
	{/if}
</section>

<style>
	@layer components {
		.head {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem 1rem;
			align-items: baseline;
		}
		ul {
			display: grid;
			gap: 0.35rem;
			margin: 0;
			padding-inline-start: 1.2rem;
		}
		li .subtle {
			font-size: var(--text-sm);
		}
		p {
			margin: 0;
		}
	}
</style>
