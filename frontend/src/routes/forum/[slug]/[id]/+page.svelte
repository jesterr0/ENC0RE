<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// A forum topic: its posts 25 a page, the reply box, and the author's and
	// moderators' controls. Every control here is also checked by the server.
	import { tick } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type ForumCategory, type ForumPost, type ForumTopicPage } from '#lib/api.ts';
	import MarkdownField from '#lib/MarkdownField.svelte';
	import MemberName from '#lib/MemberName.svelte';
	import Pager from '#lib/Pager.svelte';
	import Select from '#lib/components/Select.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { linkLabel, setUnread, titleHref, topicHref } from '#lib/forum.ts';

	type Params = { get(key: string): string | null };
	const topicId = $derived(Number(page.params.id));
	let data = $state<ForumTopicPage | null>(null);
	let error = $state<string | null>(null);
	let notice = $state<string | null>(null);
	let busy = $state(false);
	let replyText = $state('');
	let editing = $state<{ id: number; text: string } | null>(null);
	let editingTitle = $state<string | null>(null);
	let categories = $state<ForumCategory[]>([]);
	let moveTo = $state('');
	// What the confirm dialog is about.
	let confirming = $state<{ kind: 'topic' } | { kind: 'post'; post: ForumPost } | null>(null);
	let confirmOpen = $state(false);
	let limit = $state(20000);
	let perPage = $state(25);

	const topic = $derived(data?.topic ?? null);

	async function load(id: number, params: Params) {
		try {
			const query = new URLSearchParams();
			for (const key of ['page', 'post', 'unread']) {
				const value = params.get(key);
				if (value) query.set(key, value);
			}
			const fresh = await api.forumTopic(id, query);
			data = fresh;
			error = null;
			await afterLoad(fresh, params);
		} catch (e) {
			data = null;
			error = (e as Error).message;
		}
	}

	async function afterLoad(fresh: ForumTopicPage, params: Params) {
		// The URL's slug may be stale after a move; keep it right without a reload.
		if (fresh.topic.category.slug !== page.params.slug) {
			await goto(`${topicHref(fresh.topic)}${page.url.search}${page.url.hash}`, { replace: true, reset: false });
		}
		const target = params.get('post')
			? Number(params.get('post'))
			: params.get('unread')
				? fresh.first_unread_post_id
				: null;
		await tick();
		if (target) document.getElementById(`post-${target}`)?.scrollIntoView();
		// Reading this page marks its posts seen.
		const last = fresh.posts.at(-1);
		if (fresh.topic.state === 'published' && last) {
			api.markForumRead(fresh.topic.id, last.id).then((r) => setUnread(r.unread), () => {});
		}
	}

	$effect(() => {
		load(topicId, page.url.searchParams);
	});

	$effect(() => {
		api.forumCategories().then(
			(c) => {
				categories = c.categories;
				limit = c.limits.body;
				perPage = c.limits.posts_per_page;
			},
			() => {}
		);
	});

	async function run(fn: () => Promise<unknown>, done?: string) {
		busy = true;
		notice = null;
		error = null;
		try {
			await fn();
			if (done) notice = done;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function reload() {
		return load(topicId, page.url.searchParams);
	}

	function sendReply(event: SubmitEvent) {
		event.preventDefault();
		if (!topic || !replyText.trim()) return;
		const t = topic;
		return run(async () => {
			const saved = await api.replyForumTopic(t.id, replyText);
			replyText = '';
			await goto(`${topicHref(t, `post=${saved.id}`)}#post-${saved.id}`, { reset: false });
		});
	}

	async function quote(post: ForumPost) {
		const quoted = post.body
			.trim()
			.split('\n')
			.map((line) => `> ${line}`)
			.join('\n');
		// The empty ">" line keeps the header its own paragraph inside the quote.
		const block = `> @${post.author ?? 'someone'} wrote:\n>\n${quoted}\n\n`;
		replyText = replyText.trim() ? `${replyText.trimEnd()}\n\n${block}` : block;
		await tick();
		const box = document.getElementById('forum-reply') as HTMLTextAreaElement | null;
		box?.focus();
		box?.setSelectionRange(box.value.length, box.value.length);
	}

	function saveEdit(event: SubmitEvent) {
		event.preventDefault();
		const target = editing;
		if (!target) return;
		return run(async () => {
			await api.editForumPost(target.id, target.text);
			editing = null;
			await reload();
		}, 'Post saved.');
	}

	function saveTitle(event: SubmitEvent) {
		event.preventDefault();
		if (!topic || editingTitle === null) return;
		const t = topic;
		const title = editingTitle;
		return run(async () => {
			await api.updateForumTopic(t.id, { title });
			editingTitle = null;
			await reload();
		});
	}

	function moderate(patch: { pinned?: boolean; locked?: boolean }, done: string) {
		if (!topic) return;
		const t = topic;
		return run(async () => {
			await api.updateForumTopic(t.id, patch);
			await reload();
		}, done);
	}

	function move() {
		if (!topic || !moveTo) return;
		const t = topic;
		const target = categories.find((c) => String(c.id) === moveTo);
		return run(async () => {
			const row = await api.updateForumTopic(t.id, { category_id: Number(moveTo) });
			moveTo = '';
			await goto(topicHref(row), { replace: true, reset: false });
		}, `Moved to ${target?.name ?? 'another category'}.`);
	}

	function unlink() {
		if (!topic) return;
		const t = topic;
		return run(async () => {
			await api.updateForumTopic(t.id, { link: null });
			await reload();
		}, 'Title link removed.');
	}

	function publish() {
		if (!topic) return;
		const t = topic;
		return run(async () => {
			await api.publishForumTopic(t.id);
			await reload();
		}, 'Published.');
	}

	function restore(post: ForumPost) {
		return run(async () => {
			await api.restoreForumPost(post.id);
			await reload();
		}, 'Post restored.');
	}

	function askConfirm(what: NonNullable<typeof confirming>) {
		confirming = what;
		confirmOpen = true;
	}

	function confirmed() {
		const what = confirming;
		if (!what || !topic) return;
		const t = topic;
		confirmOpen = false;
		if (what.kind === 'topic') {
			return run(async () => {
				await api.deleteForumTopic(t.id);
				await goto(`/forum/${t.category.slug}`);
			});
		}
		return run(async () => {
			await api.removeForumPost(what.post.id);
			await reload();
		}, 'Post removed.');
	}
</script>

<main class="stack forum-topic-page">
	<nav class="crumbs subtle" aria-label="Breadcrumb">
		<a href="/forum">Forum</a>
		{#if data}› <a href={`/forum/${data.category.slug}`}>{data.category.name}</a>{/if}
	</nav>

	{#if error && !data}
		<p class="error" role="alert">{error}</p>
	{:else if !data || !topic}
		<p class="muted">Loading…</p>
	{:else}
		{@const rights = data.rights}
		<header class="topic-head stack">
			{#if editingTitle !== null}
				<form class="title-form" onsubmit={saveTitle}>
					<label for="topic-title" class="visually-hidden">Title</label>
					<input id="topic-title" bind:value={editingTitle} required maxlength="150" />
					<button type="submit" disabled={busy}>Save</button>
					<button type="button" class="secondary" onclick={() => (editingTitle = null)}>Cancel</button>
				</form>
			{:else}
				<h1>
					{topic.title}
					{#if topic.pinned}<span class="forum-tag" data-tag="pinned">Pinned</span>{/if}
					{#if topic.locked}<span class="forum-tag" data-tag="locked">Locked</span>{/if}
					{#if topic.state === 'draft'}<span class="forum-tag" data-tag="draft">Draft</span>{/if}
				</h1>
			{/if}
			{#if topic.link}
				<p class="subtle">
					About <a href={titleHref(topic.link)}>{linkLabel(topic.link)}</a>
					{#if rights.edit}
						<button type="button" class="secondary small" disabled={busy} onclick={unlink}>Remove link</button>
					{/if}
				</p>
			{/if}
			{#if topic.state === 'draft'}
				<p class="draft-note">
					A draft: only you and the moderators see it.
					{#if rights.publish}<button type="button" disabled={busy} onclick={publish}>Publish</button>{/if}
				</p>
			{/if}
			<div class="controls">
				{#if rights.edit && editingTitle === null}
					<button type="button" class="secondary small" onclick={() => (editingTitle = topic.title)}>Edit title</button>
				{/if}
				{#if rights.moderate}
					<button type="button" class="secondary small" disabled={busy}
						onclick={() => moderate({ pinned: !topic.pinned }, topic.pinned ? 'Unpinned.' : 'Pinned.')}
						>{topic.pinned ? 'Unpin' : 'Pin'}</button>
					<button type="button" class="secondary small" disabled={busy}
						onclick={() => moderate({ locked: !topic.locked }, topic.locked ? 'Unlocked.' : 'Locked.')}
						>{topic.locked ? 'Unlock' : 'Lock'}</button>
					{#if categories.length > 1}
						<span class="move">
							<Select aria-label="Move to category" value={moveTo} onchange={(v) => (moveTo = v)}
								options={[
									{ value: '', label: 'Move to…' },
									...categories.filter((c) => c.id !== data!.category.id).map((c) => ({ value: String(c.id), label: c.name }))
								]} />
							<button type="button" class="secondary small" disabled={busy || !moveTo} onclick={move}>Move</button>
						</span>
					{/if}
				{/if}
				{#if rights.delete}
					<button type="button" class="secondary small danger" onclick={() => askConfirm({ kind: 'topic' })}
						>Delete topic</button>
				{/if}
			</div>
		</header>

		{#if error}<p class="error" role="alert">{error}</p>{/if}
		{#if notice}<p class="ok" role="status">{notice}</p>{/if}

		<Pager page={data.page} pages={data.pages} href={(n) => `?page=${n}`} label="Post pages, top" />

		<ol class="posts" start={(data.page - 1) * perPage + 1}>
			{#each data.posts as post (post.id)}
				<li id={`post-${post.id}`} class="card forum-post" data-post={post.id} class:removed={post.removed}
					class:new-post={data.first_unread_post_id !== null && post.id >= data.first_unread_post_id}>
					<div class="post-head">
						{#if post.author}<MemberName name={post.author} size={28} />{:else}<span class="muted">Deleted member</span>{/if}
						<Hint text={dateTime(post.created_at)}>{#snippet trigger(props)}<a {...props} class="subtle when" href={`?post=${post.id}#post-${post.id}`}
							><time datetime={post.created_at}>{ago(post.created_at)}</time></a>{/snippet}</Hint>
						{#if post.edited_at}
							<Hint text={dateTime(post.edited_at)}><span class="subtle"
								>edited{post.edited_by && post.edited_by !== post.author ? ` by ${post.edited_by}` : ''}</span></Hint>
						{/if}
					</div>

					{#if post.removed}
						<p class="muted removed-note">
							Removed by {post.removed_by ?? 'a moderator'}{post.removed_at ? ` ${ago(post.removed_at)}` : ''}.
						</p>
					{/if}
					{#if editing?.id === post.id}
						<form class="stack" onsubmit={saveEdit}>
							<MarkdownField id={`edit-${post.id}`} label="Edit post" bind:value={editing.text} maxlength={limit}
								required preview={api.previewForumMarkdown} />
							<div class="row-end">
								<button type="button" class="secondary" onclick={() => (editing = null)}>Cancel</button>
								<button type="submit" disabled={busy}>Save</button>
							</div>
						</form>
					{:else if post.body_html}
						<div class="markdown" class:dimmed={post.removed}>{@html post.body_html}</div>
					{/if}

					{#if editing?.id !== post.id}
						<div class="post-actions">
							{#if rights.reply && !post.removed}
								<button type="button" class="secondary small" onclick={() => quote(post)}>Quote</button>
							{/if}
							{#if post.can_edit && !post.removed}
								<button type="button" class="secondary small" onclick={() => (editing = { id: post.id, text: post.body })}
									>Edit</button>
							{/if}
							{#if post.can_remove}
								<button type="button" class="secondary small danger"
									onclick={() => askConfirm({ kind: 'post', post })}>Remove</button>
							{/if}
							{#if post.can_restore}
								<button type="button" class="secondary small" disabled={busy} onclick={() => restore(post)}
									>Restore</button>
							{/if}
						</div>
					{/if}
				</li>
			{/each}
		</ol>

		<Pager page={data.page} pages={data.pages} href={(n) => `?page=${n}`} label="Post pages, bottom" />

		{#if rights.reply}
			<form class="card stack reply" onsubmit={sendReply} aria-labelledby="reply-heading">
				<h2 id="reply-heading">Reply</h2>
				{#if topic.locked}<p class="subtle">Locked: only moderators can reply.</p>
				{:else if !data.category.replies_enabled}<p class="subtle">Replies are off in this category: only moderators can reply.</p>{/if}
				<MarkdownField id="forum-reply" label="Your reply" bind:value={replyText} maxlength={limit} required
					rows={5} preview={api.previewForumMarkdown} />
				<div class="row-end"><button type="submit" disabled={busy || !replyText.trim()}>Post reply</button></div>
			</form>
		{:else if topic.state === 'published'}
			<p class="subtle">
				{topic.locked ? 'This topic is locked.' : !data.category.replies_enabled ? 'Replies are off in this category.' : ''}
			</p>
		{/if}
	{/if}
</main>

<Modal bind:open={confirmOpen}
	title={confirming?.kind === 'topic' ? `Delete “${topic?.title ?? ''}”?` : 'Remove this post?'}
	onclosed={() => (confirming = null)}>
	<p>
		{#if confirming?.kind === 'topic'}
			The topic and all {data?.total ?? 0} of its posts are deleted for good.
		{:else if confirming}
			It shows as “Removed by …” in the topic. {data?.rights.moderate ? 'Moderators can restore it.' : 'Only a moderator can bring it back.'}
		{/if}
	</p>
	<div class="row-end">
		<button type="button" class="secondary" data-autofocus onclick={() => (confirmOpen = false)}>Keep it</button>
		<button type="button" class="danger" onclick={confirmed}>{confirming?.kind === 'topic' ? 'Delete' : 'Remove'}</button>
	</div>
</Modal>

<style>
	@layer components {
		h1,
		h2,
		p {
			margin: 0;
		}
		h1 {
			display: flex;
			flex-wrap: wrap;
			gap: 0.5rem;
			align-items: center;
			overflow-wrap: anywhere;
		}
		h2 {
			font-size: var(--text-base);
		}
		.topic-head {
			gap: 0.5rem;
		}
		.title-form,
		.controls,
		.move,
		.post-head,
		.post-actions,
		.draft-note {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem 0.6rem;
			align-items: center;
		}
		.title-form input {
			flex: 1;
			min-inline-size: 16rem;
		}
		.draft-note {
			padding: 0.5rem 0.75rem;
			border: 1px dashed var(--border);
			border-radius: var(--radius-md);
		}
		.posts {
			display: grid;
			gap: 0.75rem;
			margin: 0;
			padding: 0;
			list-style: none;
		}
		.forum-post {
			display: grid;
			gap: 0.6rem;
			scroll-margin-block-start: 1rem;
		}
		.forum-post.new-post {
			border-inline-start: 4px solid var(--accent);
		}
		.forum-post:target {
			outline: 2px solid var(--accent);
		}
		.when {
			font-size: var(--text-sm);
			text-decoration: none;
		}
		.post-head .subtle {
			font-size: var(--text-sm);
		}
		.markdown {
			overflow-wrap: anywhere;
		}
		.dimmed {
			opacity: 0.6;
		}
		.removed-note {
			font-style: italic;
		}
		button.small {
			padding: 0.1rem 0.55rem;
			font-size: var(--text-xs);
		}
		button.danger:not(.secondary) {
			background: var(--danger);
			color: var(--bg);
		}
		button.secondary.danger {
			color: var(--danger);
		}
	}
</style>
