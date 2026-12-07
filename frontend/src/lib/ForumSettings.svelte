<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// Settings → Forum (docs/scope/forum.md): the module switch and the
	// categories. The switch is reachable while the module is off; categories
	// need it on (their endpoints answer 404 while it's off).
	import { api, type ForumCategory, type ForumCategoryFields } from './api.ts';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import { loadSession } from './session.svelte.ts';

	const feedback = new Feedback();
	let loaded = $state(false);
	let enabled = $state(false);
	let saved = $state(false);
	let categories = $state<ForumCategory[]>([]);
	let drafts = $state<Record<number, ForumCategoryFields>>({});
	let fresh = $state<ForumCategoryFields>(blank());
	let maxCategories = $state(50);
	let deleting = $state<ForumCategory | null>(null);
	let deleteOpen = $state(false);

	const AUDIENCE = [
		{ value: 'members', label: 'Members' },
		{ value: 'moderators', label: 'Moderators only' }
	] as const;

	function blank(): ForumCategoryFields {
		return {
			name: '',
			description: '',
			topic_policy: 'members',
			visibility: 'members',
			replies_enabled: true,
			is_news: false,
			announce: false
		};
	}

	function fields(c: ForumCategory): ForumCategoryFields {
		const { name, description, topic_policy, visibility, replies_enabled, is_news, announce } = c;
		return { name, description, topic_policy, visibility, replies_enabled, is_news, announce };
	}

	async function reloadCategories() {
		if (!saved) {
			categories = [];
			return;
		}
		const data = await api.forumCategories();
		categories = data.categories;
		maxCategories = data.limits.categories;
		drafts = Object.fromEntries(data.categories.map((c) => [c.id, fields(c)]));
	}

	$effect(() => {
		api.forumSettings().then(
			async (s) => {
				enabled = saved = s.enabled;
				await reloadCategories();
				loaded = true;
			},
			(e) => feedback.show('error', (e as Error).message)
		);
	});

	function saveSwitch(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			saved = (await api.updateForumSettings({ enabled })).enabled;
			await reloadCategories();
			// The nav link comes with the session.
			await loadSession();
		}, 'Forum settings saved.', 'forum-switch');
	}

	function dirty(c: ForumCategory) {
		return JSON.stringify(drafts[c.id]) !== JSON.stringify(fields(c));
	}

	function save(c: ForumCategory) {
		const d = drafts[c.id];
		feedback.run(async () => {
			await api.updateForumCategory(c.id, d);
			await reloadCategories();
		}, `Saved ${d.name.trim()}.`, `category-${c.id}`);
	}

	function add(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			await api.createForumCategory(fresh);
			fresh = blank();
			await reloadCategories();
		}, 'Category added.', 'category-new');
	}

	function move(index: number, by: -1 | 1) {
		const ids = categories.map((c) => c.id);
		const [id] = ids.splice(index, 1);
		ids.splice(index + by, 0, id);
		feedback.run(async () => {
			await api.orderForumCategories(ids);
			await reloadCategories();
		}, null, 'categories-list');
	}

	function confirmDelete(c: ForumCategory) {
		deleting = c;
		deleteOpen = true;
	}

	function remove() {
		const c = deleting;
		deleteOpen = false;
		if (!c) return;
		feedback.run(async () => {
			await api.deleteForumCategory(c.id);
			await reloadCategories();
		}, `Deleted ${c.name}.`, 'categories-list');
	}
</script>

{#snippet categoryFields(d: ForumCategoryFields, key: string)}
	<div class="grid">
		<div class="field">
			<label for={`forum-cat-name-${key}`}>Name</label>
			<input id={`forum-cat-name-${key}`} bind:value={d.name} required maxlength="60" />
		</div>
		<div class="field wide">
			<label for={`forum-cat-desc-${key}`}>Description</label>
			<input id={`forum-cat-desc-${key}`} bind:value={d.description} maxlength="300" />
		</div>
		<div class="field">
			<label for={`forum-cat-start-${key}`}>Who can start topics</label>
			<Select id={`forum-cat-start-${key}`} options={[...AUDIENCE]} value={d.topic_policy}
				onchange={(v) => (d.topic_policy = v)} />
		</div>
		<div class="field">
			<label for={`forum-cat-vis-${key}`}>Who sees it</label>
			<Select id={`forum-cat-vis-${key}`} options={[...AUDIENCE]} value={d.visibility}
				onchange={(v) => (d.visibility = v)} />
		</div>
		<div class="checks">
			<label class="inline"><input type="checkbox" bind:checked={d.replies_enabled} /> Replies</label>
			<label class="inline"><input type="checkbox" bind:checked={d.is_news} /> News (newest topics show on the home page)</label>
			<label class="inline"><input type="checkbox" bind:checked={d.announce} /> Announce (new topics go to announcer extensions)</label>
		</div>
	</div>
{/snippet}

<section class="card stack" aria-labelledby="forum-heading" {@attach feedback.track}>
	<h2 id="forum-heading">Forum</h2>
	<p class="muted">
		Categories of topics and replies. Managers moderate, and so do members with a label that has "Forum
		moderator" ticked (Settings → Member labels). A News category's newest topics show on the home page until a
		member dismisses them. With Announce ticked, an installed announcer extension (a chat bot, for example) posts
		each new topic. Off: the forum is hidden and everything in it is kept.
	</p>
	{#if loaded}
		<form class="stack" onsubmit={saveSwitch} data-feedback="forum-switch">
			<label class="inline"><input type="checkbox" bind:checked={enabled} /> Forum module</label>
			{#if saved}<p><a href="/forum">Open the forum</a></p>{/if}
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="forum-switch" />
		</form>

		{#if saved}
			<h3>Categories</h3>
			<div class="stack" data-feedback="categories-list">
				{#if !categories.length}<p class="muted">No categories yet.</p>{/if}
				{#each categories as c, i (c.id)}
					<fieldset class="category-row" data-feedback={`category-${c.id}`}>
						<legend>
							<a href={`/forum/${c.slug}`}>{c.name}</a>
							<span class="muted">{c.topic_count} topic{c.topic_count === 1 ? '' : 's'}</span>
						</legend>
						{@render categoryFields(drafts[c.id], String(c.id))}
						<div class="actions">
							<button type="button" class="small" onclick={() => save(c)} disabled={!dirty(c)}>Save</button>
							<button type="button" class="secondary small" onclick={() => move(i, -1)} disabled={i === 0}
								aria-label={`Move ${c.name} up`}>Up</button>
							<button type="button" class="secondary small" onclick={() => move(i, 1)}
								disabled={i === categories.length - 1} aria-label={`Move ${c.name} down`}>Down</button>
							<Hint text={c.topic_count > 0 ? 'Move or delete its topics first' : undefined}><button type="button" class="secondary small danger" onclick={() => confirmDelete(c)}
								disabled={c.topic_count > 0}>Delete</button></Hint>
						</div>
						<FeedbackLine {feedback} at={`category-${c.id}`} />
					</fieldset>
				{/each}
				<FeedbackLine {feedback} at="categories-list" />
			</div>

			<form class="stack" onsubmit={add} data-feedback="category-new">
				<h3>Add a category</h3>
				{@render categoryFields(fresh, 'new')}
				<div>
					<button type="submit" disabled={categories.length >= maxCategories}>Add category</button>
				</div>
				<FeedbackLine {feedback} at="category-new" />
			</form>
		{/if}
	{/if}
	<FeedbackLine {feedback} />
</section>

<Modal bind:open={deleteOpen} title={`Delete ${deleting?.name ?? ''}?`} onclosed={() => (deleting = null)}>
	<p>The category is empty, so nothing else is deleted.</p>
	<div class="row-end">
		<button type="button" class="secondary" data-autofocus onclick={() => (deleteOpen = false)}>Keep it</button>
		<button type="button" class="danger" onclick={remove}>Delete</button>
	</div>
</Modal>

<style>
	@layer components {
		h2,
		h3,
		p {
			margin: 0;
		}
		h2 {
			font-size: var(--text-lg);
		}
		h3 {
			font-size: var(--text-base);
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		.grid {
			display: grid;
			grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr));
			gap: 0.5rem 0.75rem;
			align-items: end;
		}
		.wide {
			grid-column: span 2;
		}
		@media (width < 40rem) {
			.wide {
				grid-column: auto;
			}
		}
		.field input {
			width: 100%;
		}
		.checks {
			display: grid;
			gap: 0.25rem;
		}
		.category-row {
			display: grid;
			gap: 0.6rem;
			margin: 0;
			padding: 0.75rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
		}
		legend {
			display: flex;
			gap: 0.5rem;
			padding-inline: 0.3rem;
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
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
