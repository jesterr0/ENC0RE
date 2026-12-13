<script lang="ts">
	// Settings → Member labels (docs/scope/member-labels.md): define labels that
	// show next to usernames. Assigning them is on the Members page.
	import { api, type LabelFields, type MemberLabel } from './api.ts';
	import { brand } from './branding.svelte.ts';
	import { Feedback } from './feedback.svelte.ts';
	import FeedbackLine from './FeedbackLine.svelte';
	import LabelChip from './LabelChip.svelte';
	import { reloadLabels } from './labels.svelte.ts';
	import { session } from './session.svelte.ts';
	import { isAdmin, isPolicyLabel } from '#lib/permissions.ts';
	import { contrast, effective, emptyPalette } from './palette.ts';
	import Modal from './components/Modal.svelte';
	import Select from './components/Select.svelte';

	const feedback = new Feedback();
	const admin = $derived(isAdmin(session.info?.user?.role));
	let labels = $state<MemberLabel[]>([]);
	// Working copies of each label's fields, by ID.
	let drafts = $state<Record<number, LabelFields>>({});
	let icons = $state<string[]>([]);
	let maxLabels = $state(32);
	let loaded = $state(false);
	let fresh = $state<LabelFields>(blank());
	let deleting = $state<MemberLabel | null>(null);
	let deleteOpen = $state(false);
	// Per-label minimums and exempt matter only while contribution is tracked.
	const contribution = $derived(!!session.info?.contribution_enabled);
	// A label can make its members forum moderators (docs/scope/forum.md, decision 1).
	const forum = $derived(!!session.info?.forum_enabled);

	function blank(): LabelFields {
		return { name: '', color: '#3f7f9f', icon: null, colors_name: false, visible: true, min_points: null, exempt: false, forum_moderator: false };
	}

	const iconOptions = $derived([
		{ value: '', label: 'No icon' },
		...icons.map((i) => ({ value: i, label: i.replace(/-/g, ' ') }))
	]);

	function fields(l: MemberLabel): LabelFields {
		const { name, color, icon, colors_name, visible, min_points, exempt, forum_moderator } = l;
		return { name, color, icon, colors_name, visible, min_points, exempt, forum_moderator };
	}

	async function reload() {
		const info = await api.labels();
		labels = info.labels;
		icons = info.icons;
		maxLabels = info.max_labels;
		drafts = Object.fromEntries(info.labels.map((l) => [l.id, fields(l)]));
		loaded = true;
		await reloadLabels();
	}

	$effect(() => {
		reload().catch((e) => feedback.show('error', (e as Error).message));
	});

	/** Schemes where this colour is under 4.5:1 against the page background, with
	 * the ratio. No colour reaches 4.5:1 on both the default dark and light
	 * backgrounds, so this names which one a coloured name is hard to read on. */
	function lowContrast(color: string): string[] {
		const palette = brand.info?.palette ?? emptyPalette();
		return (['dark', 'light'] as const).flatMap((scheme) => {
			const ratio = contrast(color, effective(palette, scheme, 'bg'));
			return ratio < 4.5 ? [`${scheme} (${ratio.toFixed(1)}:1)`] : [];
		});
	}

	/** An emptied number input binds as null or undefined; send null. */
	function clean(d: LabelFields): LabelFields {
		const min = d.min_points;
		return { ...d, icon: d.icon || null, min_points: typeof min === 'number' && !Number.isNaN(min) ? min : null };
	}

	function dirty(l: MemberLabel) {
		return JSON.stringify(clean(drafts[l.id])) !== JSON.stringify(fields(l));
	}

	function save(l: MemberLabel) {
		const d = drafts[l.id];
		feedback.run(async () => {
			await api.updateLabel(l.id, clean(d));
			await reload();
		}, `Saved ${d.name.trim()}.`, `label-${l.id}`);
	}

	function add(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			await api.createLabel(clean(fresh));
			fresh = blank();
			await reload();
		}, 'Label added.', 'label-new');
	}

	function move(index: number, by: -1 | 1) {
		const ids = labels.map((l) => l.id);
		const [id] = ids.splice(index, 1);
		ids.splice(index + by, 0, id);
		feedback.run(async () => {
			await api.orderLabels(ids);
			await reload();
		}, null, 'labels-list');
	}

	function confirmDelete(l: MemberLabel) {
		deleting = l;
		deleteOpen = true;
	}

	function remove() {
		const l = deleting;
		deleteOpen = false;
		if (!l) return;
		feedback.run(async () => {
			await api.deleteLabel(l.id);
			await reload();
		}, `Deleted ${l.name}.`, 'labels-list');
	}
</script>

<section class="card stack" aria-labelledby="labels-heading" {@attach feedback.track}>
	<h2 id="labels-heading">Member labels</h2>
	<p class="muted">
		Labels show next to usernames. Assign them on the Members page. Admins can use labels to grant forum
		moderation or set contribution rules. The first label in this list that
		colours names colours a member's username; icons show after it.
	</p>
	{#if admin && contribution}
		<p class="muted">
			Contribution: a member's minimum is the lowest minimum among their labels, or the site's when none sets
			one. A member with an exempt label is always on track. The Contribution page shows a change at once;
			the at-risk notice follows on the worker's next pass.
		</p>
	{/if}

	{#if loaded}
		<div class="stack" data-feedback="labels-list">
			{#if labels.length === 0}<p class="muted">No labels yet.</p>{/if}
			{#each labels as l, i (l.id)}
				{@const d = drafts[l.id]}
				{@const weak = d.colors_name ? lowContrast(d.color) : []}
				<fieldset class="label-row" data-feedback={`label-${l.id}`} disabled={!admin && isPolicyLabel(l)}>
					<legend><LabelChip label={{ ...l, ...d, icon: d.icon || null }} />
						<span class="muted">{l.member_count} member{l.member_count === 1 ? '' : 's'}</span></legend>
					<div class="grid">
						<div class="field">
							<label for={`label-name-${l.id}`}>Name</label>
							<input id={`label-name-${l.id}`} bind:value={d.name} required maxlength="32" />
						</div>
						<div class="field">
							<label for={`label-color-${l.id}`}>Colour</label>
							<input id={`label-color-${l.id}`} type="color" bind:value={d.color} />
						</div>
						<div class="field">
							<label for={`label-icon-${l.id}`}>Icon</label>
							<Select id={`label-icon-${l.id}`} options={iconOptions} value={d.icon ?? ''}
								onchange={(v) => (d.icon = v || null)} />
						</div>
						<div class="checks">
							<label class="inline"><input type="checkbox" bind:checked={d.colors_name} /> Colours the name</label>
							<label class="inline"><input type="checkbox" bind:checked={d.visible} /> Members see it</label>
							{#if (admin && forum) || d.forum_moderator}
								<label class="inline"><input type="checkbox" bind:checked={d.forum_moderator} /> Forum moderator</label>
							{/if}
						</div>
					</div>
					{#if (admin && contribution) || d.min_points !== null || d.exempt}
						<div class="grid contribution">
							<div class="field">
								<label for={`label-min-${l.id}`}>Contribution minimum</label>
								<input id={`label-min-${l.id}`} type="number" min="0" max="100000" step="0.5"
									bind:value={d.min_points} placeholder="Site's" disabled={d.exempt} />
							</div>
							<label class="inline"><input type="checkbox" bind:checked={d.exempt} /> Exempt from the minimum</label>
						</div>
					{/if}
					{#if weak.length}
						<p class="warning">
							Coloured names are under 4.5:1 against the {weak.join(' and the ')} page
							background{weak.length > 1 ? 's' : ''}: hard to read there. A lighter colour suits the dark
							scheme, a darker one the light scheme.
						</p>
					{/if}
					<div class="actions">
						<button type="button" class="small" onclick={() => save(l)} disabled={!dirty(l)}>Save</button>
						<button type="button" class="secondary small" onclick={() => move(i, -1)} disabled={i === 0}
							aria-label={`Move ${l.name} up`}>Up</button>
						<button type="button" class="secondary small" onclick={() => move(i, 1)}
							disabled={i === labels.length - 1} aria-label={`Move ${l.name} down`}>Down</button>
						<button type="button" class="secondary small danger" onclick={() => confirmDelete(l)}>Delete</button>
					</div>
					<FeedbackLine {feedback} at={`label-${l.id}`} />
				</fieldset>
			{/each}
			<FeedbackLine {feedback} at="labels-list" />
		</div>

		<form class="stack" onsubmit={add} data-feedback="label-new">
			<h3>Add a label</h3>
			<div class="grid">
				<div class="field">
					<label for="label-name-new">Name</label>
					<input id="label-name-new" bind:value={fresh.name} required maxlength="32" />
				</div>
				<div class="field">
					<label for="label-color-new">Colour</label>
					<input id="label-color-new" type="color" bind:value={fresh.color} />
				</div>
				<div class="field">
					<label for="label-icon-new">Icon</label>
					<Select id="label-icon-new" options={iconOptions} value={fresh.icon ?? ''}
						onchange={(v) => (fresh.icon = v || null)} />
				</div>
				<div class="checks">
					<label class="inline"><input type="checkbox" bind:checked={fresh.colors_name} /> Colours the name</label>
					<label class="inline"><input type="checkbox" bind:checked={fresh.visible} /> Members see it</label>
					{#if admin && forum}
						<label class="inline"><input type="checkbox" bind:checked={fresh.forum_moderator} /> Forum moderator</label>
					{/if}
				</div>
			</div>
			{#if admin && contribution}
				<div class="grid contribution">
					<div class="field">
						<label for="label-min-new">Contribution minimum</label>
						<input id="label-min-new" type="number" min="0" max="100000" step="0.5"
							bind:value={fresh.min_points} placeholder="Site's" disabled={fresh.exempt} />
					</div>
					<label class="inline"><input type="checkbox" bind:checked={fresh.exempt} /> Exempt from the minimum</label>
				</div>
			{/if}
			<div class="actions">
				<LabelChip label={{ ...fresh, slug: 'new', name: fresh.name || 'Preview', icon: fresh.icon || null }} />
				<button type="submit" disabled={labels.length >= maxLabels}>Add label</button>
			</div>
			<FeedbackLine {feedback} at="label-new" />
		</form>
	{/if}
	<FeedbackLine {feedback} />
</section>

<Modal bind:open={deleteOpen} title={`Delete ${deleting?.name ?? ''}?`} onclosed={() => (deleting = null)}>
	<p>
		{#if deleting?.member_count}
			{deleting.member_count} member{deleting.member_count === 1 ? ' has' : 's have'} this label. Deleting it
			removes it from them.
		{:else}
			No member has this label.
		{/if}
	</p>
	<div class="actions">
		<button type="button" class="secondary" data-autofocus onclick={() => (deleteOpen = false)}>Keep it</button>
		<button type="button" class="danger" onclick={remove}>Delete</button>
	</div>
</Modal>

<style>
	@layer components {
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		fieldset {
			border: 1px solid var(--border);
			border-radius: 8px;
			padding: 0.5rem 1rem 0.75rem;
			min-inline-size: 0;
			display: grid;
			gap: 0.6rem;
		}
		legend {
			display: flex;
			gap: 0.5rem;
			align-items: center;
			padding-inline: 0.25rem;
		}
		.grid {
			display: grid;
			grid-template-columns: minmax(10rem, 14rem) 5rem minmax(10rem, 14rem) 1fr;
			gap: 0.6rem;
			align-items: end;
		}
		@media (max-width: 40rem) {
			.grid {
				grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
			}
		}
		.grid > :global(*) {
			min-inline-size: 0;
		}
		.checks {
			display: grid;
			gap: 0.2rem;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		input[type='color'] {
			inline-size: 100%;
			block-size: 2.2rem;
			padding: 0.1rem;
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			gap: 0.4rem;
			align-items: center;
		}
		.warning {
			margin: 0;
			color: var(--danger);
			font-size: var(--text-sm);
		}
		button.small {
			padding: 0.2rem 0.6rem;
			font-size: var(--text-sm);
		}
		button.danger:not(.secondary) {
			background: var(--danger);
			border-color: var(--danger);
			color: var(--bg);
		}
		button.secondary.danger {
			color: var(--danger);
		}
	}
</style>
