<script lang="ts">
	import { goto } from '$app/navigation';
	import { api, type ChecklistCard, type ChecklistVisibility } from '#lib/api.ts';
	import { ago } from '#lib/format.ts';
	import { poll } from '#lib/poll.ts';
	import Progress from '#lib/Progress.svelte';
	import { session } from '#lib/session.svelte.ts';

	let lists = $state<ChecklistCard[] | null>(null);
	let loadError = $state('');
	let createError = $state('');
	let creating = $state(false);
	let saving = $state(false);
	let name = $state('');
	let description = $state('');
	let visibility = $state<ChecklistVisibility>('private');
	const groupName = $derived(session.info?.group_name || 'this site');

	let etag: string | null = null;
	let reading = false;

	// Progress here follows other members' changes too; an unchanged answer is a 304.
	async function load() {
		if (reading) return;
		reading = true;
		try {
			const next = await api.checklists(lists ? etag : null);
			if (next) {
				lists = next.data;
				etag = next.etag;
			}
			loadError = '';
		} catch (error) {
			if (!lists) loadError = (error as Error).message;
		} finally {
			reading = false;
		}
	}

	$effect(() => {
		void load();
		return poll(() => void load(), 5_000);
	});

	async function create(event: SubmitEvent) {
		event.preventDefault();
		saving = true;
		createError = '';
		try {
			const list = await api.createChecklist({ name, description, visibility });
			await goto(`/lists/${list.id}`);
		} catch (error) {
			createError = (error as Error).message;
		} finally {
			saving = false;
		}
	}
</script>

<svelte:head><title>Lists</title></svelte:head>

<main class="stack">
	<header class="page-heading">
		<h1>Lists</h1>
		{#if !creating}
			<button type="button" onclick={() => (creating = true)}>New checklist</button>
		{/if}
	</header>

	{#if creating}
		<form class="card stack create-form" onsubmit={create}>
			<h2>New checklist</h2>
			<label>Name <input bind:value={name} required maxlength="120" /></label>
			<label>Description <textarea bind:value={description} rows="2" maxlength="2000"></textarea></label>
			<div class="field">
				<label for="checklist-access">Access</label>
				<select id="checklist-access" bind:value={visibility}>
					<option value="private">Private</option>
					<option value="group">All signed-in members</option>
				</select>
			</div>
			{#if visibility === 'private'}
				<p class="muted">Share with individual members after creating the list. Staff can manage private lists owned by members.</p>
			{:else}
				<p class="muted">Everyone signed in to {groupName} can view and edit this checklist.</p>
			{/if}
			<div class="actions">
				<button type="submit" disabled={saving || !name.trim()}>Create checklist</button>
				<button type="button" class="secondary" disabled={saving} onclick={() => (creating = false)}>Cancel</button>
			</div>
			{#if createError}<p class="error" role="alert">{createError}</p>{/if}
		</form>
	{/if}

	{#if loadError}
		<p class="error" role="alert">{loadError}</p>
	{:else if lists === null}
		<p class="muted">Loading…</p>
	{:else if lists.length === 0}
		<p class="muted">No checklists yet.</p>
	{:else}
		<ul class="checklists">
			{#each lists as list (list.id)}
				<li class="card checklist">
					<h2><a href={`/lists/${list.id}`}>{list.name}</a></h2>
					{#if list.description}<p class="muted description">{list.description}</p>{/if}
					{#if list.item_count}
						<Progress done={list.done_count} total={list.item_count} label={`${list.name}: items done`} />
					{:else}
						<p class="subtle">No items yet</p>
					{/if}
					<p class="subtle">
						{list.visibility === 'private' ? 'Private' : 'All signed-in members'}
						{#if list.owner} · {list.owner}{/if}
						· Updated <time datetime={list.updated_at}>{ago(list.updated_at)}</time>
					</p>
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
			overflow-wrap: anywhere;
		}

		.page-heading,
		.actions {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-2);
		}

		.page-heading {
			justify-content: space-between;
		}

		.create-form {
			inline-size: 100%;
			max-inline-size: 38rem;
			box-sizing: border-box;
		}

		.field,
		label {
			display: grid;
			gap: var(--space-1);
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

		.checklists {
			display: grid;
			gap: var(--space-3);
			margin: 0;
			padding: 0;
			list-style: none;
		}

		.checklist {
			display: grid;
			align-content: start;
			gap: var(--space-2);
			min-inline-size: 0;
		}

		.description {
			white-space: pre-wrap;
		}

		@media (min-width: 42rem) {
			.checklists {
				grid-template-columns: repeat(2, minmax(0, 1fr));
			}
		}
	}
</style>
