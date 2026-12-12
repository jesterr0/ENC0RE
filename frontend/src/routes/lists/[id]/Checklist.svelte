<script lang="ts">
	import { goto } from '$app/navigation';
	import { Button } from '#lib/components/ui/button/index.ts';
	import Modal from '#lib/components/Modal.svelte';
	import { VList } from 'virtua/svelte';
	import Segmented from '#lib/components/Segmented.svelte';
	import Progress from '#lib/Progress.svelte';
	import { poll } from '#lib/poll.ts';
	import { session } from '#lib/session.svelte.ts';
	import { ApiError, api, type ChecklistDetail, type ChecklistItem } from '#lib/api.ts';

	let { id }: { id: number } = $props();
	let list = $state<ChecklistDetail | null>(null);
	let loadError = $state('');
	let saveError = $state('');
	let busy = $state(false);
	let loading = $state(true);
	let text = $state('');
	let username = $state('');
	let canEdit = $state(false);
	let editingList = $state(false);
	let name = $state('');
	let description = $state('');
	let editingItem = $state<ChecklistItem | null>(null);
	let originalItem: ChecklistItem | null = null;
	let filter = $state<'all' | 'open' | 'done'>('all');
	let query = $state('');
	let pendingRead: AbortController | undefined;
	// The shown list's ETag: an unchanged list answers 304, so checking often is cheap.
	let etag: string | null = null;
	let active = false;
	let confirmOpen = $state(false);
	let confirmation = $state<{
		title: string;
		description: string;
		label: string;
		destructive?: boolean;
		run: () => Promise<void>;
	} | null>(null);

	const groupName = $derived(session.info?.group_name || 'this site');

	const terms = $derived(query.toLowerCase().split(/\s+/).filter(Boolean));
	const items = $derived(
		list?.items.filter((item) => {
			if (filter !== 'all' && item.done !== (filter === 'done')) return false;
			if (!terms.length) return true;
			const haystack = `${item.title} ${item.note}`.toLowerCase();
			return terms.every((term) => haystack.includes(term));
		}) ?? []
	);
	// Short lists render plainly; long ones scroll inside a box that draws only the visible rows.
	const VIRTUAL_FROM = 30;

	const done = $derived(list?.items.filter((item) => item.done).length ?? 0);
	const total = $derived(list?.items.length ?? 0);

	// Other members' changes show within a few seconds.
	const CHECK_EVERY_MS = 3_000;

	$effect(() => {
		active = true;
		etag = null;
		void load();
		const stop = poll(() => {
			if (!busy && !pendingRead) void load();
		}, CHECK_EVERY_MS);
		return () => {
			active = false;
			stop();
			pendingRead?.abort();
		};
	});

	async function load() {
		pendingRead?.abort();
		const read = new AbortController();
		pendingRead = read;
		try {
			if (!Number.isSafeInteger(id) || id <= 0) throw new ApiError(404, 'Checklist not found.');
			const next = await api.checklist(id, list ? etag : null, read.signal);
			if (!read.signal.aborted) {
				if (next) {
					list = next.data;
					etag = next.etag;
				}
				loadError = '';
			}
		} catch (cause) {
			if (read.signal.aborted) return;
			if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) {
				list = null;
				etag = null;
				editingList = false;
				editingItem = null;
				text = '';
			}
			if (!list) loadError = (cause as Error).message;
		} finally {
			if (pendingRead === read) {
				pendingRead = undefined;
				loading = false;
			}
		}
	}

	async function save(action: () => Promise<void>, saved?: () => void) {
		if (busy) return;
		pendingRead?.abort();
		busy = true;
		saveError = '';
		try {
			await action();
			if (!active) return;
			saved?.();
		} catch (cause) {
			if (active) saveError = (cause as Error).message;
		} finally {
			if (active) await load();
			busy = false;
		}
	}

	function editItem(item: ChecklistItem) {
		originalItem = { ...item };
		editingItem = { ...item };
	}

	function confirm(action: NonNullable<typeof confirmation>) {
		saveError = '';
		confirmation = action;
		confirmOpen = true;
	}

	function shareWithEveryone() {
		confirm({
			title: 'Share with all members?',
			description: `Everyone signed in to ${groupName} will be able to view and edit this checklist.`,
			label: 'Share with all members',
			run: () => api.setChecklistVisibility(id, 'group')
		});
	}

	function removeChecklist() {
		confirm({
			title: 'Delete this checklist?',
			description: 'The checklist and all its items will be permanently deleted.',
			label: 'Delete checklist',
			destructive: true,
			run: async () => {
				await api.deleteChecklist(id);
				await goto('/lists');
			}
		});
	}

	function removeItem(item: ChecklistItem) {
		confirm({
			title: 'Remove this item?',
			description: `“${item.title}” will be removed from the checklist.`,
			label: 'Remove item',
			destructive: true,
			run: async () => {
				await api.deleteChecklistItem(id, item.id);
				editingItem = null;
			}
		});
	}
</script>

<svelte:head><title>{list?.name ?? 'Checklist'} · Lists</title></svelte:head>

<main class="stack">
	<nav aria-label="Breadcrumb"><a href="/lists">← Lists</a></nav>
	{#if loadError || (saveError && !confirmOpen)}<p class="error" role="alert">{loadError || saveError}</p>{/if}
	{#if !list}
		{#if loading}<p class="muted">Loading…</p>{/if}
	{:else}
		<header class="stack">
			<div class="heading-row">
				<div class="checklist-heading">
					<h1>{list.name}</h1>
					<p class="muted">
						{list.visibility === 'private' ? 'Private' : 'All signed-in members'}
						{#if list.owner} · {list.owner}{/if}
						{#if !list.can_edit} · View only{/if}
					</p>
				</div>
				<div class="actions">
					<Button variant="outline" class="no-underline text-(--text)" href={`/api/lists/${id}/export`} download>Export Markdown</Button>
					{#if list.can_edit && !editingList}
						<Button variant="outline" onclick={() => {
							if (!list) return;
							name = list.name;
							description = list.description;
							editingList = true;
						}}>Edit checklist</Button>
					{/if}
				</div>
			</div>
			{#if editingList && list.can_edit}
				<form class="card stack" onsubmit={(event) => {
					event.preventDefault();
					void save(() => api.updateChecklist(id, { name, description }), () => (editingList = false));
				}}>
					<label>Name <input bind:value={name} required maxlength="120" /></label>
					<label>Description <textarea bind:value={description} maxlength="2000" rows="2"></textarea></label>
					<div class="actions">
						<button type="submit" disabled={busy || !name.trim()}>Save checklist</button>
						<button type="button" class="secondary" disabled={busy} onclick={() => (editingList = false)}>Cancel</button>
					</div>
				</form>
			{:else if list.description}
				<p class="description">{list.description}</p>
			{/if}
		</header>

		{#if list.can_edit}
			<form class="card stack" onsubmit={(event) => {
				event.preventDefault();
				void save(() => api.addChecklistItems(id, text), () => (text = ''));
			}}>
				<div class="field">
					<label for="checklist-items">Add items</label>
					<textarea id="checklist-items" bind:value={text} rows="4" maxlength="1000000" required aria-describedby="paste-help"></textarea>
				</div>
				<div class="composer-footer">
					<p id="paste-help" class="muted">Enter one item per line or paste a Markdown task list. Use “ - ” between a title and a note.</p>
					<button type="submit" disabled={busy || !text.trim()}>Add items</button>
				</div>
			</form>
		{/if}

		<section class="stack" aria-labelledby="items-heading">
			<div class="heading-row">
				<h2 id="items-heading">Items</h2>
				{#if total}
					<Segmented label="Show items" value={filter} onchange={(v) => (filter = v)} options={[
						{ value: 'all', label: `All ${total}` },
						{ value: 'open', label: `To do ${total - done}` },
						{ value: 'done', label: `Done ${done}` }
					]} />
				{/if}
			</div>
			{#if total}<Progress {done} {total} label="Items done" />{/if}
			{#if total}
				<input type="search" class="item-search" bind:value={query} placeholder="Search items" aria-label="Search items by title or note" autocomplete="off" />
				{#if terms.length}<p class="muted" role="status">{items.length} of {total} items match</p>{/if}
			{/if}
			{#if items.length === 0}
				<p class="muted empty-items">
					{terms.length ? 'No items match your search.' : !total ? 'No items yet.' : filter === 'open' ? 'Everything is done.' : 'Nothing is done yet.'}
				</p>
			{:else}
				{#if items.length > VIRTUAL_FROM}
					<div class="virtual-box" role="list" aria-label="Items">
						<VList data={items} getKey={(item) => item.id} style="block-size: 100%">
							{#snippet children(item)}
								<div role="listitem" class="virtual-row">{@render row(item)}</div>
							{/snippet}
						</VList>
					</div>
				{:else}
					<ul class="rows">
						{#each items as item (item.id)}
							<li>{@render row(item)}</li>
						{/each}
					</ul>
				{/if}
			{/if}
		</section>

		{#if list.can_manage}
			<details class="card sharing">
				<summary>Sharing and deletion</summary>
				<div class="stack sharing-body">
					<div class="heading-row">
						<p>Visibility · {list.visibility === 'private' ? 'Private' : 'All signed-in members'}</p>
						<button type="button" class="secondary" disabled={busy}
							onclick={() => {
								if (list?.visibility === 'private') shareWithEveryone();
								else void save(() => api.setChecklistVisibility(id, 'private'));
							}}>
							{list.visibility === 'private' ? 'Share with all members' : 'Make private'}
						</button>
					</div>
					{#if list.visibility === 'private'}
						<form class="share-form" onsubmit={(event) => {
							event.preventDefault();
							void save(() => api.shareChecklist(id, username, canEdit), () => {
								username = '';
								canEdit = false;
							});
						}}>
							<label>Member username <input bind:value={username} required minlength="2" maxlength="64" /></label>
							<div class="field">
								<label for="member-access">Access</label>
								<select id="member-access" bind:value={canEdit}>
									<option value={false}>Can view</option>
									<option value={true}>Can edit</option>
								</select>
							</div>
							<button type="submit" disabled={busy || username.trim().length < 2}>Share</button>
						</form>
						{#if list.members.length}
							<ul class="rows">
								{#each list.members as member (member.user_id)}
									<li class="actions">
										<span class="member-name">{member.username}</span>
										<button type="button" class="secondary" disabled={busy}
											aria-label={`${member.can_edit ? 'Make view-only' : 'Allow editing for'} ${member.username}`}
											onclick={() => save(() => api.shareChecklist(id, member.username, !member.can_edit))}>
											{member.can_edit ? 'Make view-only' : 'Allow editing'}
										</button>
										<button type="button" class="secondary" disabled={busy}
											aria-label={`Revoke access for ${member.username}`}
											onclick={() => save(() => api.unshareChecklist(id, member.user_id))}>Revoke access</button>
									</li>
								{/each}
							</ul>
						{/if}
					{/if}
					<div><button type="button" class="secondary" disabled={busy} onclick={removeChecklist}>Delete checklist</button></div>
				</div>
			</details>
		{/if}
	{/if}
</main>

{#snippet row(item: ChecklistItem)}
	{#if list}
		<div class="card">
			{#if list.can_edit && editingItem?.id === item.id}
				<form class="stack" onsubmit={(event) => {
					event.preventDefault();
					if (!editingItem || !originalItem) return;
					const { title, note } = editingItem;
					const changes = {
						title: title !== originalItem.title ? title : undefined,
						note: note !== originalItem.note ? note : undefined
					};
					void save(() => api.updateChecklistItem(id, item.id, changes), () => (editingItem = null));
				}}>
					<label>Title <input bind:value={editingItem.title} maxlength="300" required /></label>
					<label>Note <input bind:value={editingItem.note} maxlength="1000" /></label>
					<div class="actions">
						<button type="submit" disabled={busy || !editingItem.title.trim()}>Save item</button>
						<button type="button" class="secondary" disabled={busy} onclick={() => (editingItem = null)}>Cancel</button>
						<button type="button" class="secondary" disabled={busy} onclick={() => removeItem(item)}>Remove item</button>
					</div>
				</form>
			{:else}
				<div class="item-row">
					<div class="item-content">
						<label class="item-label">
							<input type="checkbox" checked={item.done} disabled={busy || !list.can_edit}
								onchange={(event) => {
									const checked = event.currentTarget.checked;
									event.currentTarget.checked = item.done;
									void save(() => api.updateChecklistItem(id, item.id, { done: checked }));
								}} />
							<span class:done={item.done}>{item.title}</span>
						</label>
						{#if item.note}<p class="muted item-note">{item.note}</p>{/if}
					</div>
					{#if list.can_edit}
						<button type="button" class="secondary" aria-label={`Edit ${item.title}`} disabled={busy} onclick={() => editItem(item)}>Edit</button>
					{/if}
				</div>
			{/if}
		</div>
	{/if}
{/snippet}

<Modal bind:open={confirmOpen} title={confirmation?.title ?? ''} onclosed={() => (confirmation = null)}>
	{#if confirmation}
		<p class="muted confirmation-description">{confirmation.description}</p>
		{#if saveError}<p class="error" role="alert">{saveError}</p>{/if}
		<div class="row-end">
			<Button variant="outline" data-autofocus onclick={() => (confirmOpen = false)}>Cancel</Button>
			<Button variant={confirmation.destructive ? 'destructive' : 'default'} disabled={busy} onclick={() => {
				if (confirmation) void save(confirmation.run, () => (confirmOpen = false));
			}}>{confirmation.label}</Button>
		</div>
	{/if}
</Modal>

<style>
	@layer components {

		h1,
		h2,
		p {
			margin: 0;
			overflow-wrap: anywhere;
		}

		.heading-row,
		.actions,
		.composer-footer {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-2);
		}

		.heading-row,
		.composer-footer {
			justify-content: space-between;
		}

		.checklist-heading {
			display: grid;
			gap: var(--space-1);
			flex: 1 1 14rem;
			min-inline-size: 0;
		}

		.description {
			white-space: pre-wrap;
		}

		.field,
		form label {
			display: grid;
			gap: var(--space-1);
			min-inline-size: 0;
			font-weight: 500;
		}

		form :is(input, textarea, select) {
			box-sizing: border-box;
			inline-size: 100%;
			min-inline-size: 0;
			font-weight: 400;
		}

		textarea {
			resize: vertical;
		}

		.composer-footer > p {
			flex: 1 1 18rem;
		}

		.composer-footer p {
			font-size: var(--text-sm);
		}

		.item-search {
			box-sizing: border-box;
			inline-size: 100%;
		}

		.virtual-box {
			block-size: min(70vh, 48rem);
		}

		.virtual-row {
			padding-block-end: var(--space-2);
		}

		.empty-items {
			padding: var(--space-4);
			border: 1px dashed var(--border);
			border-radius: var(--radius-md);
		}

		.rows {
			display: grid;
			gap: var(--space-2);
			margin: 0;
			padding: 0;
			list-style: none;
		}

		.item-row,
		.item-label {
			display: flex;
			align-items: flex-start;
			gap: var(--space-2);
		}

		.item-content {
			flex: 1;
			min-inline-size: 0;
			overflow-wrap: anywhere;
		}

		.item-label input {
			flex: none;
			margin-inline: 0;
		}

		.done {
			text-decoration: line-through;
		}

		.item-note {
			margin-inline-start: calc(1em + var(--space-2));
		}

		.confirmation-description {
			overflow-wrap: anywhere;
		}

		.sharing summary {
			cursor: pointer;
			font-weight: 500;
		}

		.sharing-body {
			margin-block-start: var(--space-3);
		}

		.share-form {
			display: grid;
			gap: var(--space-2);
			align-items: end;
			justify-items: start;
		}

		.share-form > :is(label, .field) {
			justify-self: stretch;
		}

		.member-name {
			margin-inline-end: auto;
			overflow-wrap: anywhere;
		}

		@media (min-width: 38rem) {
			.share-form {
				grid-template-columns: minmax(0, 1fr) minmax(8rem, auto) auto;
			}
		}
	}
</style>
