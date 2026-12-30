<script lang="ts">
	// Settings → Variants: the variant profile (attributes, qualifiers, the claimable
	// combinations) and the claims that no longer fit it.
	import { beforeNavigate } from '$app/navigation';
	import { tick } from 'svelte';
	import {
		api,
		type AttributeDef,
		type Group,
		type NameTrial,
		type ProfileChange,
		type ProfileDef,
		type QualifierDef,
		type ReviewItem,
		type ValueDef
	} from '#lib/api.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';
	import Select from '#lib/components/Select.svelte';
	import { isAdmin } from '#lib/permissions.ts';
	import { session } from '#lib/session.svelte.ts';

	const admin = $derived(isAdmin(session.info?.user?.role));

	const SLUG = '[a-z0-9][a-z0-9\\-]{0,31}';
	const MAX_COMBINATIONS = 64;
	const MAX_QUALIFIERS = 4;

	let group = $state<Group | null>(null);
	// Loading errors. Results of actions appear beside the control used (feedback.svelte.ts).
	let error = $state<string | null>(null);
	const feedback = new Feedback();

	// Profile editor (a working copy of the current definition)
	let attributes = $state<AttributeDef[]>([]);
	let enabled = $state<Set<string>>(new Set());
	// Optional on any variant, outside the combinations (decision 0003).
	let qualifiers = $state<QualifierDef[]>([]);
	let preview = $state<ProfileChange | null>(null);
	let review = $state<ReviewItem[]>([]);
	// Try a release name against the profile being edited.
	let trialName = $state('');
	let trial = $state<NameTrial | null>(null);
	let trialError = $state<string | null>(null);

	// Mirrors variants::variant_key in the core (core/src/variants.rs).
	function variantKey(assignment: Record<string, string>) {
		return Object.keys(assignment)
			.sort()
			.map((k) => `${k}=${assignment[k]}`)
			.join('|');
	}

	const combinations = $derived.by(() => {
		let out: Record<string, string>[] = [{}];
		for (const attr of attributes) {
			const next: Record<string, string>[] = [];
			for (const partial of out)
				for (const v of attr.values) if (v.key) next.push({ ...partial, [attr.key]: v.key });
			out = next;
			if (out.length > MAX_COMBINATIONS * 4) break;
		}
		return attributes.length ? out : [];
	});

	function labelFor(assignment: Record<string, string>) {
		return attributes
			.map((a) => a.values.find((v) => v.key === assignment[a.key])?.label ?? assignment[a.key])
			.join(' · ');
	}

	const cleanAliases = (values: ValueDef[]) =>
		values.map((v) => ({ ...v, aliases: (v.aliases ?? []).filter((a) => a.trim()) }));
	const definition = $derived<ProfileDef>({
		attributes: attributes.map((a) => ({
			...a,
			// Drop carried keys whose value was renamed or removed.
			values: cleanAliases(a.values).map((v) => ({
				...v,
				carries: (v.carries ?? []).filter((c) => c !== v.key && a.values.some((o) => o.key === c))
			})),
			default: a.default || null
		})),
		variants: combinations.filter((c) => enabled.has(variantKey(c))),
		qualifiers: qualifiers.map((q) => ({
			...q,
			values: cleanAliases(q.values)
		}))
	});
	const attributePresets = $derived(
		(group?.profile.attribute_presets ?? []).filter((p) => !attributes.some((a) => a.key === p.key))
	);
	const presets = $derived(
		(group?.profile.qualifier_presets ?? []).filter((p) => !qualifiers.some((q) => q.key === p.key))
	);


	// Edits made here and not yet applied (or discarded). Leaving the tab would lose them.
	let dirty = false;

	function load(g: Group) {
		group = g;
		attributes = structuredClone(g.profile.definition.attributes);
		enabled = new Set(g.profile.variants.map((v) => v.key));
		qualifiers = structuredClone(g.profile.definition.qualifiers ?? []);
		preview = null;
		dirty = false;
	}

	async function reload() {
		try {
			load(await api.group());
			review = await api.profileReview();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		void reload().then(async () => {
			if (window.location.hash !== '#review-heading') return;
			await tick();
			document.getElementById('review-heading')?.scrollIntoView();
		});
	});

	beforeNavigate((nav) => {
		if (!dirty) return;
		// Closing or reloading the tab gets the browser's own prompt; in-app links ask here.
		if (nav.willUnload || !confirm('Leave without applying your variant edits? They will be lost.'))
			nav.cancel();
	});

	const run = (fn: () => Promise<unknown>, message?: string) => feedback.run(fn, message);

	function toggleVariant(key: string, on: boolean) {
		const next = new Set(enabled);
		if (on) next.add(key);
		else next.delete(key);
		enabled = next;
		preview = null;
		dirty = true;
	}

	function edited() {
		preview = null;
		dirty = true;
	}

	function addAttribute(preset?: AttributeDef) {
		if (!preset) {
			attributes.push({ key: '', label: '', values: [{ key: '', label: '', aliases: [] }], default: null });
			edited();
			return;
		}
		// Every combination of the new attribute with a combination already ticked
		// starts ticked, so adding one is a trim, not a re-tick of everything.
		const before = attributes.map((a) => a.key);
		attributes.push(structuredClone($state.snapshot(preset)));
		const next = new Set(enabled);
		for (const combo of combinations) {
			const old = variantKey(Object.fromEntries(before.map((k) => [k, combo[k]])));
			if (enabled.has(old)) next.add(variantKey(combo));
		}
		enabled = next;
		edited();
	}

	function removeAttribute(i: number) {
		attributes.splice(i, 1);
		edited();
	}

	function addValue(attr: AttributeDef) {
		attr.values.push({ key: '', label: '', aliases: [] });
		edited();
	}

	function removeValue(attr: AttributeDef, i: number) {
		attr.values.splice(i, 1);
		edited();
	}

	function addQualifier(preset?: QualifierDef) {
		qualifiers.push(
			preset
				? structuredClone($state.snapshot(preset))
				: { key: '', label: '', values: [{ key: '', label: '', aliases: [] }] }
		);
		edited();
	}

	function removeQualifier(i: number) {
		qualifiers.splice(i, 1);
		edited();
	}

	function setAliases(value: { aliases: string[] }, text: string) {
		value.aliases = text.split(',').map((a) => a.trim());
		edited();
	}

	function toggleCarry(value: ValueDef, key: string, on: boolean) {
		const now = (value.carries ?? []).filter((c) => c !== key);
		value.carries = on ? [...now, key] : now;
		edited();
	}

	const carryCount = (attr: AttributeDef) =>
		attr.values.reduce((n, v) => n + (v.carries?.length ?? 0), 0);

	async function tryName(event: SubmitEvent) {
		event.preventDefault();
		trialError = null;
		try {
			trial = await api.tryName(trialName.trim(), definition);
		} catch (e) {
			trial = null;
			trialError = (e as Error).message;
		}
	}

	/** "Resolution: 2160p" for a key and value the parser reported. */
	function readAs(key: string, values: string[]) {
		const def = [...attributes, ...qualifiers].find((a) => a.key === key);
		const label = (v: string) => def?.values.find((x) => x.key === v)?.label ?? v;
		return `${def?.label || key}: ${values.map(label).join(' or ')}`;
	}

	const OUTCOME: Record<NameTrial['outcome'], string> = {
		ok: 'Matches one variant',
		ambiguous: 'Ambiguous: fits several variants (goes to review)',
		none: 'Fits no claimable variant',
		missing: 'Names no value for an attribute without a default'
	};

	function runPreview() {
		run(async () => {
			preview = await api.previewProfile(definition);
		});
	}

	async function apply() {
		let text = '';
		const ok = await run(async () => {
			const change = await api.applyProfile(definition);
			await reload();
			text = `Profile version ${change.version} applied. ${change.rekeyed_claims} claims and ${change.rekeyed_releases} releases re-keyed.`;
		});
		if (ok) feedback.show('ok', text, 'profile');
	}

	function scopeOf(item: ReviewItem) {
		return item.media_type === 'tv' ? `Season ${item.season_number}` : 'Movie';
	}
</script>

<div class="tab" {@attach feedback.track}>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<FeedbackLine {feedback} at="top" />

	{#if group}
		{#if admin}<section class="card stack" aria-labelledby="profile-heading" data-feedback="profile">
			<div>
				<h2 id="profile-heading">Release variants</h2>
				<p class="muted">
					Version {group.profile.version}. Attributes describe what makes two releases of the same
					title different. Tick the combinations members can claim. Changes apply to new claims;
					active claims are re-keyed where possible and anything that no longer fits is listed for
					review, never cancelled.
				</p>
				<p class="muted">
					Release names are matched on each value's label and aliases, as whole words, ignoring case
					and punctuation ("Dolby.Vision" is "dolby vision"). Resolution (<code>res</code>), dynamic
					range (<code>dr</code>), source and cut also know the usual spellings (4K, UHD, DoVi, HDR10+,
					WEB-DL…); your labels and aliases count where those find nothing. Try a name below before
					applying.
				</p>
			</div>
	
			{#each attributes as attr, ai (ai)}
				<fieldset class="attribute">
					<legend>Attribute {ai + 1}</legend>
					<div class="row">
						<div class="field">
							<label for={`attr-label-${ai}`}>Label</label>
							<input id={`attr-label-${ai}`} bind:value={attr.label} oninput={edited} required
								maxlength="40" />
						</div>
						<div class="field">
							<label for={`attr-key-${ai}`}>Key</label>
							<input id={`attr-key-${ai}`} bind:value={attr.key} oninput={edited} required
								pattern={SLUG} class="mono" />
						</div>
						<div class="field">
							<label for={`attr-default-${ai}`}>Default for older claims</label>
							<Select id={`attr-default-${ai}`} value={attr.default ?? ''}
								onchange={(key) => { attr.default = key || null; edited(); }} options={[
									{ value: '', label: 'None' },
									...attr.values.filter((v) => v.key).map((v) => ({ value: v.key, label: v.label || v.key }))
								]} />
						</div>
						<button type="button" class="secondary small" onclick={() => removeAttribute(ai)}
							disabled={attributes.length === 1}>Remove attribute</button>
					</div>
					<ul class="values">
						{#each attr.values as value, vi (vi)}
							<li class="row">
								<input aria-label={`Value ${vi + 1} label`} placeholder="Label"
									bind:value={value.label} oninput={edited} maxlength="40" />
								<input aria-label={`Value ${vi + 1} key`} placeholder="key" class="mono"
									bind:value={value.key} oninput={edited} pattern={SLUG} />
								<input aria-label={`${attr.label || 'Attribute'} value ${vi + 1} aliases`} class="grow"
									placeholder="Other spellings, comma-separated" value={(value.aliases ?? []).join(', ')}
									onchange={(e) => setAliases(value, e.currentTarget.value)} />
								<button type="button" class="secondary small" onclick={() => removeValue(attr, vi)}
									disabled={attr.values.length === 1}>Remove</button>
							</li>
						{/each}
					</ul>
					<button type="button" class="secondary small" onclick={() => addValue(attr)}>Add value</button>
					{#if attr.values.filter((v) => v.key).length > 1}
						<details open={carryCount(attr) > 0}>
							<summary>Layers{carryCount(attr) ? ` (${carryCount(attr)})` : ''}</summary>
							<p class="muted">
								Tick what a value also is: Dolby Vision carries HDR10, its base layer. A release that
								names several values (DV HDR) matches the one that carries the others, here Dolby
								Vision, instead of going to review.
							</p>
							<ul class="values">
								{#each attr.values.filter((v) => v.key) as value, i (i)}
									<li class="row carries">
										<span class="carrier">{value.label || value.key} carries</span>
										{#each attr.values.filter((o) => o.key && o.key !== value.key) as other, j (j)}
											<label class="inline">
												<input type="checkbox" checked={value.carries?.includes(other.key) ?? false}
													onchange={(e) => toggleCarry(value, other.key, e.currentTarget.checked)} />
												{other.label || other.key}
											</label>
										{/each}
									</li>
								{/each}
							</ul>
						</details>
					{/if}
				</fieldset>
			{/each}
			<div class="row">
				{#each attributePresets as p (p.key)}
					<button type="button" class="secondary" onclick={() => addAttribute(p)}
						disabled={attributes.length >= 8}>Add {p.label.toLowerCase()}</button>
				{/each}
				<button type="button" class="secondary" onclick={() => addAttribute()}
					disabled={attributes.length >= 8}>Add attribute</button>
			</div>
	
			<div class="stack">
				<h3>Qualifiers</h3>
				<p class="muted">
					Optional extras such as cuts. A member may add one value of each qualifier to any variant
					above when claiming ("2160p · DV · Director's Cut"), or none. Each value is its own unit of
					work: a Director's Cut release completes only a Director's Cut claim. Release names are
					matched on the label and the aliases, as whole words, ignoring case and punctuation.
					Qualifiers don't count towards the {MAX_COMBINATIONS} combinations.
				</p>
			</div>
			{#each qualifiers as q, qi (qi)}
				<fieldset class="attribute">
					<legend>Qualifier {qi + 1}</legend>
					<div class="row">
						<div class="field">
							<label for={`q-label-${qi}`}>Label</label>
							<input id={`q-label-${qi}`} bind:value={q.label} oninput={edited} required maxlength="40" />
						</div>
						<div class="field">
							<label for={`q-key-${qi}`}>Key</label>
							<input id={`q-key-${qi}`} bind:value={q.key} oninput={edited} required pattern={SLUG}
								class="mono" />
						</div>
						<button type="button" class="secondary small" onclick={() => removeQualifier(qi)}>Remove qualifier</button>
					</div>
					<details open={q.values.length <= 6}>
						<summary>Values ({q.values.length})</summary>
						<ul class="values">
							{#each q.values as value, vi (vi)}
								<li class="row">
									<input aria-label={`${q.label || 'Qualifier'} value ${vi + 1} label`} placeholder="Label"
										bind:value={value.label} oninput={edited} maxlength="40" />
									<input aria-label={`${q.label || 'Qualifier'} value ${vi + 1} key`} placeholder="key"
										class="mono" bind:value={value.key} oninput={edited} pattern={SLUG} />
									<input aria-label={`${q.label || 'Qualifier'} value ${vi + 1} aliases`} class="grow"
										placeholder="Other spellings, comma-separated" value={value.aliases.join(', ')}
										onchange={(e) => setAliases(value, e.currentTarget.value)} />
									<button type="button" class="secondary small"
										onclick={() => { q.values.splice(vi, 1); edited(); }}
										disabled={q.values.length === 1}>Remove</button>
								</li>
							{/each}
						</ul>
						<button type="button" class="secondary small"
							onclick={() => { q.values.push({ key: '', label: '', aliases: [] }); edited(); }}>Add value</button>
					</details>
				</fieldset>
			{/each}
			<div class="row">
				{#each presets as p (p.key)}
					<button type="button" class="secondary" onclick={() => addQualifier(p)}
						disabled={qualifiers.length >= MAX_QUALIFIERS}>Add the {p.label.toLowerCase()} list</button>
				{/each}
				<button type="button" class="secondary" onclick={() => addQualifier()}
					disabled={qualifiers.length >= MAX_QUALIFIERS}>Add qualifier</button>
			</div>
	
			<fieldset>
				<legend>Claimable combinations</legend>
				{#if combinations.length > MAX_COMBINATIONS}
					<p class="error">Too many combinations ({combinations.length}). Remove some values.</p>
				{:else}
					<div class="combos">
						{#each combinations as combo (variantKey(combo))}
							<label class="inline">
								<input type="checkbox" checked={enabled.has(variantKey(combo))}
									onchange={(e) => toggleVariant(variantKey(combo), e.currentTarget.checked)} />
								{labelFor(combo)}
							</label>
						{/each}
					</div>
				{/if}
			</fieldset>
	
			<form class="stack try" onsubmit={tryName} aria-labelledby="try-heading">
				<h3 id="try-heading">Try a release name</h3>
				<div class="row">
					<input class="grow mono" aria-label="Release name" bind:value={trialName} required maxlength="512"
						placeholder="Movie.2001.2160p.UHD.BluRay.DV.HDR.TrueHD.Atmos-GRP" />
					<button type="submit" class="secondary">Try</button>
				</div>
				<p class="muted small">Reads the name with the edits above, before you apply them. Matching also
					skips the title once it knows it; this reads the whole name.</p>
				{#if trialError}<p class="error" role="alert">{trialError}</p>{/if}
				{#if trial}
					<div class="preview" role="status">
						<p><strong>{OUTCOME[trial.outcome]}</strong>{#if trial.variants.length}:
								{trial.variants.map((v) => v.label).join(', ')}{/if}{#if trial.missing} ({trial.missing}){/if}</p>
						<ul>
							{#each Object.entries(trial.attributes) as [key, values] (key)}
								<li>{readAs(key, values)}</li>
							{:else}
								<li class="muted">No attribute values found.</li>
							{/each}
							<li class="muted">
								Group: {trial.group ?? 'none'} · {trial.scope ?? 'movie or unknown'}{#if trial.season !== null}
									· season {trial.season}{/if}
							</li>
						</ul>
					</div>
				{/if}
			</form>
	
			<div class="row">
				<button type="button" class="secondary" onclick={runPreview}
					disabled={definition.variants.length === 0}>Preview changes</button>
				<button type="button" onclick={apply} disabled={!preview}>Apply as version {group.profile.version + 1}</button>
				<button type="button" class="secondary" onclick={reload}>Discard edits</button>
			</div>
			<FeedbackLine {feedback} at="profile" />
	
			{#if preview}
				<div class="preview" role="status">
					<p>
						Applying re-keys <strong>{preview.rekeyed_claims}</strong> active claims and
						<strong>{preview.rekeyed_releases}</strong> releases.
						{#if preview.review.length}
							<strong>{preview.review.length}</strong> claims would need review:
						{:else}
							No claims need review.
						{/if}
					</p>
					{#if preview.review.length}
						<ul>
							{#each preview.review as item (item.claim_id)}
								<li>
									{item.title} ({scopeOf(item)}) by {item.member}:
									<code>{item.variant_key}</code>
									{item.reason === 'collision' ? 'collides with another claim' : 'is not in the new profile'}
								</li>
							{/each}
						</ul>
					{/if}
				</div>
			{/if}
		</section>{/if}

		<section class="card stack" aria-labelledby="review-heading">
			<h2 id="review-heading">Claims needing review</h2>
			{#if review.length === 0}
				<p class="muted">Every active claim fits the current profile.</p>
			{:else}
				<p class="muted">
					These active claims use a variant that is not in the current profile. Cancel or keep them;
					nothing happens automatically.
				</p>
				<ul>
					{#each review as item (item.claim_id)}
						<li>
							{item.title} ({scopeOf(item)}) by {item.member}: <code>{item.variant_key}</code>
							{#if item.reason === 'collision'}(another claim holds <code>{item.proposed_key}</code>){/if}
						</li>
					{/each}
				</ul>
			{/if}
		</section>
	{:else if !error}
		<p class="muted">Loading…</p>
	{/if}
</div>

<style>
	@layer components {
		.tab {
			display: grid;
			gap: 1.5rem;
		}
		h2 {
			margin: 0;
			font-size: var(--text-lg);
		}
		h3 {
			margin: 0;
			font-size: var(--text-base);
		}
		details summary {
			cursor: pointer;
			margin-block-end: 0.4rem;
		}
		fieldset {
			border: 1px solid var(--border);
			border-radius: 8px;
			padding: 0.75rem 1rem;
			display: grid;
			gap: 0.6rem;
		}
		.grow {
			flex: 1;
			min-width: 14rem;
		}
		.row {
			display: flex;
			flex-wrap: wrap;
			gap: 0.6rem;
			align-items: end;
		}
		.values {
			list-style: none;
			padding: 0;
			margin: 0;
			display: grid;
			gap: 0.4rem;
		}
		.combos {
			display: grid;
			grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr));
			gap: 0.4rem 1rem;
		}
		.inline {
			display: flex;
			gap: 0.4rem;
			align-items: center;
		}
		.carries {
			align-items: center;
			gap: 0.4rem 1rem;
		}
		.carrier {
			min-width: 12rem;
		}
		.mono {
			font-family: ui-monospace, monospace;
			width: 9rem;
		}
		button.small {
			padding: 0.2rem 0.6rem;
			font-size: var(--text-sm);
		}
		.preview {
			border-left: 4px solid var(--accent);
			padding-left: 0.75rem;
		}
	}
</style>
