<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// A forum category's topics: pinned first, then by last activity, 30 a page.
	import { page } from '$app/state';
	import { api, type ForumTopics } from '#lib/api.ts';
	import MemberName from '#lib/MemberName.svelte';
	import Pager from '#lib/Pager.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { linkLabel, setUnread, titleHref, topicHref } from '#lib/forum.ts';

	const slug = $derived(page.params.slug ?? '');
	const pageNo = $derived(Math.max(1, Number(page.url.searchParams.get('page')) || 1));
	let data = $state<ForumTopics | null>(null);
	let error = $state<string | null>(null);
	let busy = $state(false);

	async function load(s: string, n: number) {
		try {
			data = await api.forumTopics(s, n);
			error = null;
		} catch (e) {
			data = null;
			error = (e as Error).message;
		}
	}

	$effect(() => {
		load(slug, pageNo);
	});

	async function markRead() {
		if (!data) return;
		busy = true;
		try {
			setUnread((await api.markForumAllRead(data.category.id)).unread);
			await load(slug, pageNo);
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main class="stack forum-category-page">
	<nav class="crumbs subtle" aria-label="Breadcrumb"><a href="/forum">Forum</a></nav>
	{#if error}
		<p class="error" role="alert">{error}</p>
	{:else if !data}
		<p class="muted">Loading…</p>
	{:else}
		{@const c = data.category}
		<div class="page-head">
			<div>
				<h1>
					{c.name}
					{#if c.visibility === 'moderators'}<span class="forum-tag" data-tag="staff">Moderators only</span>{/if}
				</h1>
				{#if c.description}<p class="muted">{c.description}</p>{/if}
			</div>
			<div class="actions">
				{#if c.can_start}<a class="button-link" href={`/forum/new?category=${c.slug}`}>New topic</a>{/if}
				{#if data.topics.some((t) => t.unread)}
					<button type="button" class="secondary" disabled={busy} onclick={markRead}>Mark all read</button>
				{/if}
			</div>
		</div>
		{#if !c.replies_enabled}<p class="subtle">Replies are off in this category.</p>{/if}

		{#if !data.topics.length}
			<p class="muted">No topics yet.</p>
		{:else}
			<div class="table-wrapper">
				<table class="forum-topics">
					<thead>
						<tr>
							<th scope="col">Topic</th>
							<th scope="col" class="num">Replies</th>
							<th scope="col">Last post</th>
						</tr>
					</thead>
					<tbody>
						{#each data.topics as t (t.id)}
							<tr class="forum-topic-row" data-topic={t.id} class:unread={t.unread}>
								<td>
									<div class="topic-title">
										{#if t.pinned}<span class="forum-tag" data-tag="pinned">Pinned</span>{/if}
										{#if t.locked}<span class="forum-tag" data-tag="locked">Locked</span>{/if}
										{#if t.state === 'draft'}<span class="forum-tag" data-tag="draft">Draft</span>{/if}
										<a href={topicHref(t)}>{t.title}</a>
										{#if t.unread}<a class="forum-tag" data-tag="new" href={topicHref(t, 'unread=1')}
												>New<span class="visually-hidden"> posts in {t.title}</span></a
											>{/if}
									</div>
									<div class="subtle meta">
										{#if t.author}<MemberName name={t.author} size={16} />{/if}
										<Hint text={dateTime(t.created_at)}><time datetime={t.created_at}>{ago(t.published_at ?? t.created_at)}</time></Hint>
										{#if t.link}· <a href={titleHref(t.link)}>{linkLabel(t.link)}</a>{/if}
									</div>
								</td>
								<td class="num">{t.reply_count}</td>
								<td class="subtle last">
									{#if t.last_author}<MemberName name={t.last_author} size={16} />{/if}
									<Hint text={dateTime(t.last_post_at)}>{#snippet trigger(props)}<a {...props} href={topicHref(t, t.last_post_id ? `post=${t.last_post_id}` : '')}
										>{ago(t.last_post_at)}</a>{/snippet}</Hint>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			<Pager page={data.page} pages={data.pages} href={(n) => `?page=${n}`} label="Topic pages" />
		{/if}
	{/if}
</main>

<style>
	@layer components {
		h1,
		p {
			margin: 0;
		}
		h1 {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem;
			align-items: center;
		}
		.page-head,
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem 0.75rem;
			align-items: center;
		}
		.page-head {
			justify-content: space-between;
		}
		.topic-title {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
			font-weight: 500;
		}
		.forum-topic-row.unread .topic-title > a:not(.forum-tag) {
			font-weight: 700;
		}
		.meta,
		.last {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
			font-size: var(--text-sm);
		}
		.num {
			text-align: end;
			font-variant-numeric: tabular-nums;
		}
		a.forum-tag {
			text-decoration: none;
		}
	}
</style>
