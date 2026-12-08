<script lang="ts">
	import { isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// Forum (docs/scope/forum.md): the categories a member can see, with counts,
	// the last post and how many topics have new posts.
	import { goto } from '$app/navigation';
	import { api, type ForumCategories } from '#lib/api.ts';
	import MemberName from '#lib/MemberName.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { setUnread } from '#lib/forum.ts';
	import { session } from '#lib/session.svelte.ts';

	const manager = $derived(isStaff(session.info?.user?.role));
	let data = $state<ForumCategories | null>(null);
	let error = $state<string | null>(null);
	let q = $state('');
	let busy = $state(false);

	async function load() {
		try {
			data = await api.forumCategories();
			error = null;
			setUnread(data.unread);
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		load();
	});

	function search(event: SubmitEvent) {
		event.preventDefault();
		if (q.trim()) goto(`/forum/search?q=${encodeURIComponent(q.trim())}`);
	}

	async function markAllRead() {
		busy = true;
		try {
			setUnread((await api.markForumAllRead()).unread);
			await load();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main class="stack forum-page">
	<div class="page-head">
		<h1>Forum</h1>
		<div class="actions">
			{#if data?.categories.some((c) => c.can_start)}<a class="button-link" href="/forum/new">New topic</a>{/if}
			{#if data && data.unread > 0}
				<button type="button" class="secondary" disabled={busy} onclick={markAllRead}>Mark all read</button>
			{/if}
		</div>
	</div>

	<form class="search" role="search" onsubmit={search}>
		<label for="forum-q" class="visually-hidden">Search the forum</label>
		<input id="forum-q" type="search" placeholder="Search topics and posts" bind:value={q} maxlength="200" />
		<button type="submit" class="secondary">Search</button>
	</form>

	{#if error}<p class="error" role="alert">{error}</p>{/if}

	{#if !data && !error}
		<p class="muted">Loading…</p>
	{:else if data && !data.categories.length}
		<p class="muted">
			No categories yet.{#if manager}{' '}<a href="/settings/modules#forum-heading">Add one in Settings → Forum.</a>{/if}
		</p>
	{:else if data}
		<ul class="categories" aria-label="Categories">
			{#each data.categories as c (c.id)}
				<li class="card forum-category" data-category={c.slug} class:unread={c.unread > 0}>
					<div class="about">
						<h2>
							<a href={`/forum/${c.slug}`}>{c.name}</a>
							{#if c.visibility === 'moderators'}<span class="forum-tag" data-tag="staff">Moderators only</span>{/if}
							{#if c.is_news}<span class="forum-tag" data-tag="news">News</span>{/if}
							{#if c.unread}<span class="forum-tag" data-tag="new">{c.unread} new</span>{/if}
						</h2>
						{#if c.description}<p class="muted">{c.description}</p>{/if}
					</div>
					<p class="counts subtle">
						{c.topic_count} topic{c.topic_count === 1 ? '' : 's'} · {c.post_count} post{c.post_count === 1 ? '' : 's'}
					</p>
					<div class="last subtle">
						{#if c.last}
							<a href={`/forum/${c.slug}/${c.last.topic_id}?unread=1`}>{c.last.topic_title}</a>
							<span>
								{#if c.last.author}<MemberName name={c.last.author} size={16} />{/if}
								<Hint text={dateTime(c.last.at)}><time datetime={c.last.at}>{ago(c.last.at)}</time></Hint>
							</span>
						{:else}
							No topics yet.
						{/if}
					</div>
				</li>
			{/each}
		</ul>
	{/if}
</main>

<style>
	@layer components {
		h1,
		h2,
		p {
			margin: 0;
		}
		.page-head,
		.actions,
		.search {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem 0.75rem;
			align-items: center;
		}
		.page-head {
			justify-content: space-between;
		}
		.search input {
			flex: 1;
			min-inline-size: 14rem;
		}
		.categories {
			display: grid;
			gap: 0.75rem;
			margin: 0;
			padding: 0;
			list-style: none;
		}
		.forum-category {
			display: grid;
			grid-template-columns: minmax(0, 1fr) auto minmax(0, 16rem);
			gap: 0.5rem 1.25rem;
			align-items: center;
		}
		.forum-category.unread {
			border-inline-start: 4px solid var(--accent);
		}
		@media (width < 48rem) {
			.forum-category {
				grid-template-columns: minmax(0, 1fr);
			}
		}
		h2 {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
			font-size: var(--text-lg);
		}
		.counts,
		.last {
			font-size: var(--text-sm);
		}
		.last {
			display: grid;
			gap: 0.15rem;
		}
		.last a {
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
		.last span {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
	}
</style>
