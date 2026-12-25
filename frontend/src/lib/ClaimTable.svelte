<script lang="ts">
	import { untrack } from 'svelte';
	import { timestampDate } from '#lib/format.ts';
	import Hint from '#lib/components/Hint.svelte';
	// The claim form: one table row per claim, one column per attribute of the
	// group's variant profile (resolution, dynamic range, ...) and per optional
	// qualifier (cut, extra; decision 0003). Managers define both in Settings →
	// Release variants, so the columns and their values are theirs.
	//
	// - An attribute only offers values some enabled variant has with the values
	//   to its left: with "1080p · SDR" the only 1080p variant, Dynamic Range is
	//   fixed at SDR there.
	// - Each row shows the same check the server enforces (GET /api/claims/check).
	// - Each row can carry a short public label ("REPACK") every member sees.
	// - One set of private notes goes with every row; one button claims them all.
	// - With `editing`, it is one row for an existing claim (PATCH /api/claims/{id}),
	//   plus its season for a series.
	import CircleMinus from '@lucide/svelte/icons/circle-minus';
	import CirclePlus from '@lucide/svelte/icons/circle-plus';
	import {
		api,
		ApiError,
		type ClaimInfo,
		type Eligibility,
		type Group,
		type ValueDef,
		type WorkRef
	} from './api.ts';
	import Combobox from './components/Combobox.svelte';
	import Select from './components/Select.svelte';
	import { reward } from './requests.ts';

	type Profile = Group['profile'];
	interface Row {
		id: number;
		/** Base attribute key -> value key; always one of the profile's variants. */
		attrs: Record<string, string>;
		/** Qualifier key -> value key; '' is none. */
		quals: Record<string, string>;
		/** Shown to every member; matching never reads it. */
		publicLabel: string;
		elig: Eligibility | null;
		error: string | null;
		/** The member accepted a warning (a release of this already exists). */
		confirm: boolean;
		/** The member picked a value, so a season change keeps the row as it is. */
		touched: boolean;
		seq: number;
	}

	let {
		profile,
		work,
		scope,
		initial = null,
		editing = null,
		notesAllowed = true,
		taken = () => false,
		onsaved,
		oncancel
	}: {
		profile: Profile;
		/** What every row claims; the variant comes from the row. */
		work: Omit<WorkRef, 'variant_key'>;
		/** "Season 3", "Movie". */
		scope: string;
		/** A full variant key for the first row (Browse's variant filter). */
		initial?: string | null;
		/** Edit this claim instead of making new ones. */
		editing?: ClaimInfo | null;
		/** Notes are the owner's: false when a manager edits someone else's claim. */
		notesAllowed?: boolean;
		/** True when a base variant is already claimed here; new rows start elsewhere. */
		taken?: (variantKey: string) => boolean;
		/** After claiming (the number of claims made) or saving. */
		onsaved: (made: number) => void;
		/** Shows a Cancel button (in a dialog). */
		oncancel?: () => void;
	} = $props();

	const attributes = $derived(profile.definition.attributes);
	// Cuts members typed in: the profile's own, plus any added since it loaded.
	let addedValues = $state<Record<string, ValueDef[]>>({});
	const qualifiers = $derived(
		profile.definition.qualifiers.map((q) => {
			const custom = new Map<string, ValueDef>();
			for (const v of [...(profile.custom_values?.[q.key] ?? []), ...(addedValues[q.key] ?? [])])
				custom.set(v.key, v);
			return { ...q, values: [...q.values, ...custom.values()], custom: new Set(custom.keys()) };
		})
	);
	const variants = $derived(profile.variants);
	const columns = $derived(attributes.length + qualifiers.length + (editing ? 1 : 2));

	let rows = $state<Row[]>([]);
	let nextId = 0;
	let notes = $state('');
	let season = $state<number | null>(null);
	let confirmUnlisted = $state(false);
	// From the last finished check, so they don't come and go while one runs.
	let needsUnlisted = $state(false);
	let limitCheck = $state<Eligibility | null>(null);
	let busy = $state(false);
	let failure = $state<string | null>(null);

	const same = (a: Record<string, string>, b: Record<string, string>) =>
		Object.keys(b).every((k) => a[k] === b[k]);
	const variantOf = (attrs: Record<string, string>) =>
		variants.find((v) => same(v.assignment, attrs));

	/** A full key split into the base variant's values and the qualifiers'. */
	function split(key: string) {
		const attrs: Record<string, string> = {};
		const quals: Record<string, string> = {};
		const base = new Set(attributes.map((a) => a.key));
		for (const pair of key.split('|')) {
			const [k, v] = pair.split('=');
			(base.has(k) ? attrs : quals)[k] = v;
		}
		return { attrs, quals };
	}

	/** The first variant not claimed here and not in `others`. */
	function freeAttrs(others: Row[]) {
		const used = (v: (typeof variants)[number]) =>
			taken(v.key) || others.some((r) => same(r.attrs, v.assignment));
		return { ...(variants.find((v) => !used(v)) ?? variants[0]).assignment };
	}

	function makeRow(key: string | null): Row {
		let attrs: Record<string, string> = {};
		let quals: Record<string, string> = {};
		if (key) ({ attrs, quals } = split(key));
		if (!variantOf(attrs) || !Object.keys(attrs).length) {
			attrs = freeAttrs(rows);
			quals = {};
		}
		return { id: nextId++, attrs, quals, publicLabel: '', elig: null, error: null, confirm: false, touched: false, seq: 0 };
	}

	$effect(() => {
		// The first row once the profile is here.
		if (rows.length || !variants.length) return;
		if (editing) {
			season = editing.season_number;
			notes = editing.notes ?? '';
		}
		rows.push({ ...makeRow(editing?.variant_key ?? initial), publicLabel: editing?.public_label ?? '' });
		check(rows[0]);
	});

	// Another season in the dialog: the rows, labels and notes stay, the checks run again.
	let checkedSeason: number | null | undefined;
	$effect(() => {
		const next = work.season_number;
		untrack(() => {
			const first = checkedSeason === undefined;
			if (next === checkedSeason) return;
			checkedSeason = next;
			if (first || editing) return;
			confirmUnlisted = false;
			if (rows.length === 1 && !rows[0].touched && !initial) rows[0].attrs = freeAttrs([]);
			rows.forEach(check);
		});
	});

	function addRow() {
		rows.push(makeRow(null));
		check(rows[rows.length - 1]);
	}

	function removeRow(row: Row) {
		rows = rows.filter((r) => r.id !== row.id);
	}

	const fullKey = (row: Row) =>
		Object.entries({ ...row.attrs, ...Object.fromEntries(Object.entries(row.quals).filter(([, v]) => v)) })
			.sort(([a], [b]) => (a < b ? -1 : 1))
			.map(([k, v]) => `${k}=${v}`)
			.join('|');
	const unchanged = (row: Row) =>
		!!editing && fullKey(row) === editing.variant_key && season === editing.season_number;
	const noSeason = $derived.by(() => {
		const n = editing ? season : work.season_number;
		return work.media_type === 'tv' && (n === null || n < 0);
	});
	const target = () => ({ ...work, season_number: editing ? season : work.season_number });

	async function check(row: Row) {
		const variant = variantOf(row.attrs);
		const seq = ++row.seq;
		row.elig = null;
		row.error = null;
		row.confirm = false;
		if (unchanged(row) || noSeason) needsUnlisted = false;
		if (!variant || unchanged(row) || noSeason) return;
		try {
			const result = await api.checkClaim({ ...target(), variant_key: variant.key }, row.quals);
			// An edit keeps its own place under the limit.
			if (editing && result.blocked === 'limit_reached') {
				result.blocked = null;
				result.blocked_message = null;
			}
			if (seq !== row.seq) return;
			row.elig = result;
			needsUnlisted = !result.season_listed;
			if (!editing) limitCheck = result;
		} catch (e) {
			if (seq === row.seq) row.error = (e as Error).message;
		}
	}

	/** Values of attribute `i` some variant has, given the values to its left. */
	function optionsFor(row: Row, i: number) {
		const left = attributes.slice(0, i).map((a) => a.key);
		const fits = variants.filter((v) => left.every((k) => v.assignment[k] === row.attrs[k]));
		const attr = attributes[i];
		return attr.values
			.filter((v) => fits.some((x) => x.assignment[attr.key] === v.key))
			.map((v) => ({ value: v.key, label: v.label }));
	}

	/** Picking a value keeps the values to its right where a variant still has
	 * them, else takes the first one that fits. */
	function setAttr(row: Row, i: number, value: string) {
		const attrs: Record<string, string> = {};
		attributes.slice(0, i).forEach((a) => (attrs[a.key] = row.attrs[a.key]));
		attrs[attributes[i].key] = value;
		for (const a of attributes.slice(i + 1)) {
			const fits = variants.filter((v) => same(v.assignment, attrs));
			const keep = fits.some((v) => v.assignment[a.key] === row.attrs[a.key]);
			attrs[a.key] = keep ? row.attrs[a.key] : (fits[0]?.assignment[a.key] ?? row.attrs[a.key]);
		}
		if (!variantOf(attrs)) return;
		row.attrs = attrs;
		row.touched = true;
		check(row);
	}

	function setQual(row: Row, key: string, value: string) {
		row.quals = { ...row.quals, [key]: value };
		row.touched = true;
		check(row);
	}

	/** Make a cut from typed text (or find the listed one it names); returns its key. */
	async function createValue(qualifier: string, label: string) {
		const value = await api.addQualifierValue(qualifier, label);
		if (value.custom)
			addedValues[qualifier] = [
				...(addedValues[qualifier] ?? []),
				{ key: value.key, label: value.label, aliases: value.aliases }
			];
		return value.key;
	}

	function setSeason(value: string) {
		season = value === '' ? null : Number(value);
		confirmUnlisted = false;
		rows.forEach(check);
	}

	const duplicateOf = (row: Row) => {
		const i = rows.findIndex((r) => fullKey(r) === fullKey(row));
		return i >= 0 && rows[i].id !== row.id ? i + 1 : null;
	};

	const limit = $derived(limitCheck?.claim_limit != null ? limitCheck : null);
	const overLimit = $derived(
		!!limit && limit.claim_limit !== null && limit.active_claims + rows.length > limit.claim_limit
	);
	const notesTooLong = $derived(notes.length > 1000);
	const rowReady = (r: Row) =>
		unchanged(r) ||
		(!!r.elig &&
			!r.elig.blocked &&
			(!r.elig.needs_confirmation || r.confirm) &&
			duplicateOf(r) === null);
	const ready = $derived(
		rows.length > 0 &&
			!overLimit &&
			!notesTooLong &&
			(!needsUnlisted || confirmUnlisted) &&
			rows.every(rowReady)
	);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!ready || busy) return;
		busy = true;
		failure = null;
		if (editing) await save(rows[0]);
		else await claimAll();
		busy = false;
	}

	async function save(row: Row) {
		const variant = variantOf(row.attrs);
		if (!editing || !variant) return;
		try {
			await api.editClaim(editing.id, {
				...(work.media_type === 'tv' && { season_number: season }),
				variant_key: variant.key,
				qualifiers: row.quals,
				...(notesAllowed && { notes: notes.trim() || null }),
				public_label: row.publicLabel.trim() || null,
				confirm: row.confirm,
				confirm_unlisted: confirmUnlisted
			});
			onsaved(1);
		} catch (e) {
			row.error = (e as Error).message;
			if (e instanceof ApiError && e.code) check(row);
		}
	}

	async function claimAll() {
		let made = 0;
		for (const row of [...rows]) {
			const variant = variantOf(row.attrs);
			if (!variant) continue;
			try {
				await api.createClaim(
					{ ...work, variant_key: variant.key },
					{
						confirm: row.confirm,
						confirmUnlisted,
						qualifiers: row.quals,
						notes: notes.trim() || null,
						publicLabel: row.publicLabel.trim() || null
					}
				);
				made++;
				rows = rows.filter((r) => r.id !== row.id);
			} catch (e) {
				row.error = (e as Error).message;
				// Someone else won the race or the rules changed: show the fresh state.
				if (e instanceof ApiError && e.code) check(row);
			}
		}
		if (made) onsaved(made);
		if (rows.length) {
			failure = 'Some claims did not go through. Fix or remove those rows and try again.';
		} else {
			notes = '';
			addRow();
		}
	}

	const label = $derived(
		editing
			? 'Save'
			: rows.length > 1
				? `Claim ${rows.length} for ${scope}`
				: `Claim ${scope}`
	);
</script>

<form class="claim-form" onsubmit={submit} aria-label={editing ? 'Edit claim' : `Claim ${scope}`}>
	{#if editing && work.media_type === 'tv'}
		<div class="field season">
			<label for="claim-edit-season">Season</label>
			<input id="claim-edit-season" type="number" inputmode="numeric" min="0" max="9999" required
				value={season ?? ''} onchange={(e) => setSeason(e.currentTarget.value)} />
		</div>
	{/if}

	<div class="table-wrap">
		<table class="claim-table">
			<thead>
				<tr>
					{#each attributes as attr (attr.key)}<th scope="col">{attr.label}</th>{/each}
					{#each qualifiers as q (q.key)}<th scope="col">{q.label}</th>{/each}
					<th scope="col">Public label</th>
					{#if !editing}<th scope="col" class="remove-col"><span class="visually-hidden">Remove</span></th>{/if}
				</tr>
			</thead>
			{#each rows as row, i (row.id)}
				{@const dup = duplicateOf(row)}
				{@const n = rows.length > 1 ? ` (claim ${i + 1})` : ''}
				<tbody class="claim-row">
					<tr>
						{#each attributes as attr, ai (attr.key)}
							{@const options = optionsFor(row, ai)}
							<td data-label={attr.label}>
								<Select
									class="w-full"
									aria-label={`${attr.label}${n}`}
									value={row.attrs[attr.key]}
									{options}
									disabled={options.length < 2}
									onchange={(v) => setAttr(row, ai, v)}
								/>
							</td>
						{/each}
						{#each qualifiers as q (q.key)}
							<td data-label={q.label}>
								<Combobox
									aria-label={`${q.label}${n}`}
									value={row.quals[q.key] ?? ''}
									options={q.values.map((v) => ({ value: v.key, label: v.label, note: q.custom.has(v.key) ? 'custom' : undefined }))}
									placeholder="None"
									noneLabel="None"
									onchange={(v) => setQual(row, q.key, v)}
									oncreate={(label) => createValue(q.key, label)}
								/>							</td>
						{/each}
						<td data-label="Public label" class="label-col">
							<input type="text" maxlength="40" placeholder="e.g. REPACK" autocomplete="off"
								aria-label={`Public label${n}`} aria-describedby="claim-label-help"
								bind:value={row.publicLabel} />
						</td>
						{#if !editing}
							<td class="remove-col">
								<Hint text="Remove this row"><button type="button" class="icon-button danger" disabled={rows.length < 2}
									aria-label={`Remove claim ${i + 1}`}
									onclick={() => removeRow(row)}><CircleMinus aria-hidden="true" /></button></Hint>
							</td>
						{/if}
					</tr>
					<tr class="status-row">
						<td colspan={columns}>
							<p class="status" aria-live="polite">
								{#if dup}
									<span class="error">Same as claim {dup}.</span>
								{:else if row.error}
									<span class="error">{row.error}</span>
								{:else if unchanged(row)}
									<span class="muted">Current variant.</span>
								{:else if noSeason}
									<span class="muted">Enter a season number.</span>
								{:else if !row.elig}
									<span class="muted">Checking…</span>
								{:else if row.elig.blocked}
									<span class="error">{row.elig.blocked_message ?? 'Not claimable.'}</span>
								{:else}
									<span class="ok">Open: {row.elig.variant_label}</span>
								{/if}
								{#if row.elig?.requested_on.length}
									<span class="muted">· requested on
										{#each row.elig.requested_on as r, ri (ri)}
											{#if ri > 0}, {/if}{#if r.url}<a href={r.url} rel="noopener noreferrer" target="_blank">{r.source}</a
												>{:else}{r.source}{/if}{#if reward(r.reward_amount, r.reward_unit)}{` (${reward(r.reward_amount, r.reward_unit)})`}{/if}
										{/each}</span>
								{/if}
							</p>
							{#if row.elig && !row.elig.blocked && row.elig.releases.length}
								<div class="warn">
									<p><strong>A release of this already exists:</strong></p>
									<ul>
										{#each row.elig.releases as r (r.id)}
											<li>{r.title} <span class="muted">· seen {timestampDate(r.first_seen_at)}</span></li>
										{/each}
									</ul>
									{#if row.elig.needs_confirmation}
										<label class="inline">
											<input type="checkbox" bind:checked={row.confirm} />
											{editing ? 'Change it anyway' : 'Claim it anyway'}
										</label>
									{/if}
								</div>
							{/if}
						</td>
					</tr>
				</tbody>
			{/each}
		</table>
	</div>

	<small id="claim-label-help" class="muted">
		The public label is optional and every member sees it. It doesn't affect which release completes the claim.
	</small>

	{#if !editing}
		<button type="button" class="add-row secondary" onclick={addRow} disabled={!variants.length}>
			<CirclePlus aria-hidden="true" /> Add a row
		</button>
	{/if}

	{#if notesAllowed}
		<div class="field notes">
			<label for="claim-notes">Notes for yourself</label>
			<textarea id="claim-notes" rows="3" maxlength="1000" bind:value={notes}
				placeholder="Source details, encoding reminders, things to check…"
				aria-describedby="claim-notes-help"></textarea>
			<small id="claim-notes-help" class:error={notesTooLong}>
				Private: nobody else sees them, managers included.{#if !editing}{' '}They go with every row claimed here.{/if}{' '}
				{notes.length.toLocaleString()} / 1,000 characters.
			</small>
		</div>
	{/if}

	{#if limit && limit.claim_limit !== null}
		<p class={overLimit ? 'error' : 'muted'}>
			You have {limit.active_claims} of {limit.claim_limit} active claims; this adds {rows.length}.
		</p>
	{/if}
	{#if failure}<p class="error" role="alert">{failure}</p>{/if}

	<div class="actions">
		<!-- Beside the buttons, so nothing moves when it appears. -->
		{#if needsUnlisted}
			<label class="unlisted">
				<input type="checkbox" bind:checked={confirmUnlisted} />
				TMDB doesn't list {editing ? `Season ${season}` : scope}. {editing ? 'Use' : 'Claim'} it anyway
			</label>
		{/if}
		{#if oncancel}
			<button type="button" class="secondary" onclick={oncancel}>Cancel</button>
		{/if}
		<button type="submit" disabled={!ready || busy}>
			{busy ? (editing ? 'Saving…' : 'Claiming…') : label}
		</button>
	</div>
</form>

<style>
	@layer components {
		.claim-form {
			display: grid;
			gap: var(--space-3);
		}
		.table-wrap {
			container-type: inline-size;
			border: 1px solid var(--border);
			border-radius: var(--radius, 0.5rem);
			background: var(--surface);
			overflow-x: auto;
		}
		.claim-table {
			width: 100%;
			border-collapse: collapse;
		}
		.claim-table th {
			padding: var(--space-2) var(--space-3);
			text-align: left;
			font-size: var(--text-sm);
			font-weight: 600;
			color: var(--muted);
			border-bottom: 1px solid var(--border);
			white-space: nowrap;
		}
		.claim-table td {
			padding: var(--space-2) var(--space-3) 0;
			vertical-align: middle;
			min-width: 8rem;
		}
		.claim-row + .claim-row {
			border-top: 1px solid var(--border);
		}
		.label-col input {
			width: 100%;
		}
		.claim-table .remove-col {
			width: 1%;
			min-width: 0;
			text-align: center;
		}
		.status-row td {
			padding-block: var(--space-1) var(--space-2);
		}
		.status {
			margin: 0;
			font-size: var(--text-sm);
		}
		.icon-button {
			display: inline-grid;
			place-items: center;
			padding: 0.3rem;
			background: none;
			border: none;
			color: var(--danger);
			cursor: pointer;
		}
		.icon-button:disabled {
			color: var(--muted);
			opacity: 0.4;
			cursor: default;
		}
		.add-row {
			justify-self: start;
			display: inline-flex;
			align-items: center;
			gap: 0.4rem;
		}
		.add-row :global(svg),
		.icon-button :global(svg) {
			width: 1.2em;
			height: 1.2em;
		}
		.field {
			display: grid;
			gap: var(--space-1);
		}
		.field label {
			font-size: var(--text-sm);
			font-weight: 600;
		}
		.season input {
			width: 7rem;
		}
		.notes textarea {
			width: 100%;
			resize: vertical;
		}
		.notes small {
			color: var(--muted);
		}
		.notes small.error {
			color: var(--danger);
		}
		.warn {
			margin: var(--space-2) 0 0;
			padding: var(--space-2) var(--space-3);
			border-left: 3px solid var(--danger);
			font-size: var(--text-sm);
		}
		.warn p,
		.warn ul {
			margin: 0;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
			margin-block-start: var(--space-2);
		}
		.actions {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			justify-content: end;
			gap: var(--space-3);
		}
		.unlisted {
			display: flex;
			align-items: center;
			gap: 0.4rem;
			margin-inline-end: auto;
			font-size: var(--text-sm);
		}

		/* Narrow screens: each row becomes a card with labelled fields. */
		@container (width < 40rem) {
			.claim-table thead {
				position: absolute;
				width: 1px;
				height: 1px;
				overflow: hidden;
				clip-path: inset(50%);
			}
			.claim-table,
			.claim-table tbody,
			.claim-table tr,
			.claim-table td {
				display: block;
				width: auto;
			}
			.claim-table td {
				min-inline-size: 0;
			}
			.claim-table td[data-label]::before {
				content: attr(data-label);
				display: block;
				margin-block-end: var(--space-1);
				font-size: var(--text-sm);
				font-weight: 600;
				color: var(--muted);
			}
			.claim-table .remove-col:has(button:disabled) {
				display: none;
			}
			.claim-table .remove-col {
				width: auto;
				text-align: end;
			}
			.claim-table :global(.app-select),
			.claim-table :global(.app-combobox input),
			.label-col input,
			.claim-table .icon-button {
				min-block-size: 2.75rem;
			}
			.claim-table .icon-button {
				min-inline-size: 2.75rem;
			}
		}
		@media (width < 48rem) {
			.add-row,
			.actions button {
				min-block-size: 2.75rem;
			}
		}
		@container (28rem <= width < 40rem) {
			.claim-row > tr:first-child {
				display: grid;
				grid-template-columns: repeat(2, minmax(0, 1fr));
			}
			.claim-table .remove-col {
				grid-column: 1 / -1;
			}
		}
	}
</style>
