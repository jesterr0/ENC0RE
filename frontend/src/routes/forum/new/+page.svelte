<script lang="ts">
	// Start a topic. ?category=<slug> picks the category; the title page sends
	// ?media_type=&tmdb_id=&season=&title= to link the topic to that title.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type ForumCategory, type ForumLinkFields } from '#lib/api.ts';
	import MarkdownField from '#lib/MarkdownField.svelte';
	import Select from '#lib/components/Select.svelte';

	let categories = $state<ForumCategory[] | null>(null);
	let limits = $state({ title: 150, body: 20000 });
	let error = $state<string | null>(null);
	let busy = $state(false);
	let slug = $state(page.url.searchParams.get('category') ?? '');
	let title = $state('');
	let body = $state('');
	let draft = $state(false);

	function linkFromUrl(params: { get(key: string): string | null }): ForumLinkFields | null {
		const mediaType = params.get('media_type');
		const tmdbId = Number(params.get('tmdb_id'));
		if ((mediaType !== 'movie' && mediaType !== 'tv') || !Number.isInteger(tmdbId) || tmdbId <= 0) return null;
		const season = params.get('season');
		return { media_type: mediaType, tmdb_id: tmdbId, season: mediaType === 'tv' && season ? Number(season) : null };
	}

	let link = $state(linkFromUrl(page.url.searchParams));
	const linkName = page.url.searchParams.get('title');

	const startable = $derived((categories ?? []).filter((c) => c.can_start));

	$effect(() => {
		api.forumCategories().then(
			(c) => {
				categories = c.categories;
				limits = { title: c.limits.title, body: c.limits.body };
				const usable = c.categories.filter((x) => x.can_start);
				if (!usable.some((x) => x.slug === slug)) slug = usable[0]?.slug ?? '';
			},
			(e) => (error = (e as Error).message)
		);
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!slug) return;
		busy = true;
		error = null;
		try {
			const made = await api.createForumTopic(slug, { title, body, draft, link });
			await goto(`/forum/${made.category_slug}/${made.id}`);
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<main class="stack forum-new-page">
	<nav class="crumbs subtle" aria-label="Breadcrumb"><a href="/forum">Forum</a></nav>
	<h1>New topic</h1>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if categories && !startable.length}
		<p class="muted">There is no category you can start a topic in.</p>
	{:else if categories}
		<form class="card stack" onsubmit={submit}>
			<div class="field">
				<label for="topic-category">Category</label>
				<Select id="topic-category" bind:value={slug}
					options={startable.map((c) => ({ value: c.slug, label: c.name }))} />
			</div>
			<div class="field">
				<label for="topic-title">Title</label>
				<input id="topic-title" bind:value={title} required maxlength={limits.title} />
			</div>
			{#if link}
				<p class="linked">
					About <a href={`/title/${link.media_type}/${link.tmdb_id}`}
						>{linkName ?? `${link.media_type === 'tv' ? 'Series' : 'Movie'} ${link.tmdb_id}`}{link.season !== null
							? ` · ${link.season === 0 ? 'Specials' : `Season ${link.season}`}`
							: ''}</a>
					<button type="button" class="secondary small" onclick={() => (link = null)}>Remove link</button>
				</p>
			{/if}
			<MarkdownField id="topic-body" label="Post" bind:value={body} maxlength={limits.body} required rows={10}
				preview={api.previewForumMarkdown} />
			<label class="inline">
				<input type="checkbox" bind:checked={draft} />
				Save as a draft (only you and the moderators see it until you publish it)
			</label>
			<div class="row-end">
				<a class="secondary-link" href={slug ? `/forum/${slug}` : '/forum'}>Cancel</a>
				<button type="submit" disabled={busy || !slug}>{draft ? 'Save draft' : 'Post topic'}</button>
			</div>
		</form>
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</main>

<style>
	@layer components {
		h1,
		p {
			margin: 0;
		}
		.field input {
			width: 100%;
		}
		.linked,
		.inline {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
		}
		.secondary-link {
			align-self: center;
		}
		button.small {
			padding: 0.1rem 0.55rem;
			font-size: var(--text-xs);
		}
	}
</style>
