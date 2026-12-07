<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	import {
		api,
		type AttributeDef,
		type CatalogStatus,
		type Group,
		type NameTrial,
		type ProfileChange,
		type ProfileDef,
		type QualifierDef,
		type ReviewItem,
		type Scope,
		type TwoFactorLevel,
		type ValueDef
	} from '#lib/api.ts';
	import BrandingSettings from '#lib/BrandingSettings.svelte';
	import ThemeSettings from '#lib/ThemeSettings.svelte';
	import ContributionSettings from '#lib/ContributionSettings.svelte';
	import BlockSettings from '#lib/BlockSettings.svelte';
	import LabelSettings from '#lib/LabelSettings.svelte';
	import ToolsSettings from '#lib/ToolsSettings.svelte';
	import ForumSettings from '#lib/ForumSettings.svelte';
	import RequestSettings from '#lib/RequestSettings.svelte';
	import NavigationSettings from '#lib/components/NavigationSettings.svelte';
	import { brand } from '#lib/branding.svelte.ts';
	import { session } from '#lib/session.svelte.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';
	import Select from '#lib/components/Select.svelte';
	import { ago, dateTime } from '#lib/format.ts';

	const SLUG = '[a-z0-9][a-z0-9\\-]{0,31}';
	const MAX_COMBINATIONS = 64;
	const MAX_QUALIFIERS = 4;

	let group = $state<Group | null>(null);
	// Loading errors. Results of actions appear beside the control used (feedback.svelte.ts).
	let error = $state<string | null>(null);
	const feedback = new Feedback();

	// Group basics
	let name = $state('');
	let scopes = $state<Scope[]>([]);
	// Svelte binds number inputs as numbers; an empty input gives null/undefined.
	let limit = $state<number | null | undefined>(null);
	let releaseRule = $state<'warn' | 'block'>('warn');
	let lifetime = $state<number | null | undefined>(null);
	let reminder = $state<number | null | undefined>(3);

	// Matching
	let groupTags = $state('');
	let tolerance = $state<number | null | undefined>(0);

	// Catalog copy from TMDB-Service
	let refreshHours = $state<number | null | undefined>(6);
	let requireTwoFactor = $state<TwoFactorLevel>('off');
	let catalog = $state<CatalogStatus | null>(null);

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

	// Mirrors enc0re.variants.variant_key in the backend.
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
			values: cleanAliases(a.values),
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

	function load(g: Group) {
		group = g;
		name = g.name;
		scopes = [...g.scopes];
		limit = g.active_limit;
		releaseRule = g.existing_release_rule;
		lifetime = g.lifetime_days;
		reminder = g.reminder_days;
		groupTags = g.group_tags.join(', ');
		tolerance = g.tolerance_hours;
		refreshHours = g.catalog_refresh_hours;
		requireTwoFactor = g.require_two_factor;
		attributes = structuredClone(g.profile.definition.attributes);
		enabled = new Set(g.profile.variants.map((v) => v.key));
		qualifiers = structuredClone(g.profile.definition.qualifiers ?? []);
		preview = null;
	}

	async function reload() {
		try {
			load(await api.group());
			review = await api.profileReview();
			catalog = await api.catalogStatus();
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		reload();
	});

	const run = (fn: () => Promise<unknown>, message?: string) => feedback.run(fn, message);

	function saveBasics(event: SubmitEvent) {
		event.preventDefault();
		const active_limit = typeof limit === 'number' && limit > 0 ? limit : null;
		run(
			async () =>
				load(
					await api.updateGroup({
						name,
						scopes,
						active_limit,
						existing_release_rule: releaseRule,
						lifetime_days: typeof lifetime === 'number' && lifetime > 0 ? lifetime : null,
						reminder_days: typeof reminder === 'number' && reminder >= 0 ? reminder : 3
					})
				),
			'Group settings saved.'
		);
	}

	function saveMatching(event: SubmitEvent) {
		event.preventDefault();
		const tags = groupTags
			.split(',')
			.map((t) => t.trim())
			.filter(Boolean);
		run(
			async () =>
				load(
					await api.updateGroup({
						group_tags: tags,
						tolerance_hours: typeof tolerance === 'number' && tolerance >= 0 ? tolerance : 0
					})
				),
			'Matching settings saved. Sightings in review are matched again.'
		);
	}

	function saveCatalog(event: SubmitEvent) {
		event.preventDefault();
		const hours = typeof refreshHours === 'number' && refreshHours >= 1 ? Math.round(refreshHours) : 6;
		run(async () => load(await api.updateGroup({ catalog_refresh_hours: hours })), 'Saved.');
	}

	function saveSignIn(event: SubmitEvent) {
		event.preventDefault();
		run(async () => load(await api.updateGroup({ require_two_factor: requireTwoFactor })), 'Saved.');
	}

	function copyNow() {
		run(async () => {
			catalog = await api.requestCatalogRefresh();
		}, 'Requested. The worker starts the copy within a minute.');
	}

	function toggleScope(scope: Scope, on: boolean) {
		scopes = on ? [...new Set([...scopes, scope])] : scopes.filter((s) => s !== scope);
	}

	function toggleVariant(key: string, on: boolean) {
		const next = new Set(enabled);
		if (on) next.add(key);
		else next.delete(key);
		enabled = next;
		preview = null;
	}

	function edited() {
		preview = null;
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

<main {@attach feedback.track}>
	<h1>Settings</h1>
	{#if session.info?.user?.role !== 'manager'}
		<p class="error">Managers only.</p>
	{:else if group}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<FeedbackLine {feedback} at="top" />

		<form class="card stack" onsubmit={saveBasics} aria-labelledby="basics-heading" data-feedback="basics">
			<h2 id="basics-heading">Group</h2>
			<div class="field">
				<label for="group-name">Group name</label>
				<input id="group-name" bind:value={name} required maxlength="100" autocomplete="organization" />
			</div>
			<fieldset>
				<legend>What members can claim</legend>
				<label class="inline">
					<input type="checkbox" checked={scopes.includes('movie')}
						onchange={(e) => toggleScope('movie', e.currentTarget.checked)} /> Movies
				</label>
				<label class="inline">
					<input type="checkbox" checked={scopes.includes('season')}
						onchange={(e) => toggleScope('season', e.currentTarget.checked)} /> TV seasons
				</label>
			</fieldset>
			<div class="row">
				<div class="field">
					<label for="active-limit">Active claims per member</label>
					<input id="active-limit" type="number" inputmode="numeric" min="1" max="1000"
						bind:value={limit} placeholder="No limit" aria-describedby="limit-hint" />
					<small id="limit-hint" class="muted">Leave empty for no limit.</small>
				</div>
				<div class="field">
					<label for="lifetime">Claim lifetime (days)</label>
					<input id="lifetime" type="number" inputmode="numeric" min="1" max="3650"
						bind:value={lifetime} placeholder="Never expire" aria-describedby="lifetime-hint" />
					<small id="lifetime-hint" class="muted">Empty: never. Applies to new claims and renewals.</small>
				</div>
				<div class="field">
					<label for="reminder">Remind before expiry (days)</label>
					<input id="reminder" type="number" inputmode="numeric" min="0" max="365"
						bind:value={reminder} disabled={!lifetime} />
				</div>
				<div class="field">
					<label for="release-rule">When a release already exists</label>
					<Select id="release-rule" bind:value={releaseRule} options={[
						{ value: 'warn', label: 'Warn, allow after confirming' },
						{ value: 'block', label: 'Block the claim' }
					]} />
				</div>
			</div>
			<div><button type="submit" disabled={scopes.length === 0}>Save</button></div>
			<FeedbackLine {feedback} at="basics" />
		</form>

		<form class="card stack" onsubmit={saveMatching} aria-labelledby="matching-heading" data-feedback="matching">
			<h2 id="matching-heading">Release matching</h2>
			<p class="muted">
				How sightings from release sources complete claims. Sources themselves are managed under
				<a href="/releases/sources">Releases → Sources</a>.
			</p>
			<div class="row">
				<div class="field grow">
					<label for="group-tags">The group's release tags</label>
					<input id="group-tags" bind:value={groupTags} placeholder="e.g. GRP, GRP-X" autocomplete="off"
						aria-describedby="group-tags-hint" />
					<small id="group-tags-hint" class="muted">
						Comma-separated, any case. Until this is set, every sighting waits for review.
					</small>
				</div>
				<div class="field">
					<label for="tolerance">Tolerance window (hours)</label>
					<input id="tolerance" type="number" inputmode="decimal" min="0" max="168" step="0.5"
						bind:value={tolerance} aria-describedby="tolerance-hint" />
					<small id="tolerance-hint" class="muted">
						A release published this close to a claim's creation goes to review. 0: none.
					</small>
				</div>
			</div>
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="matching" />
		</form>

		<form class="card stack" onsubmit={saveCatalog} aria-labelledby="catalog-heading" data-feedback="catalog">
			<h2 id="catalog-heading">Catalog</h2>
			<p class="muted">
				Titles, seasons and posters are copied from TMDB-Service on a schedule. Browse and Suggestions
				read that copy.
			</p>
			{#if catalog && !catalog.configured}
				<p class="error">No TMDB-Service is configured (<code>ENC0RE_CATALOG_DATABASE_URL</code>).</p>
			{:else if catalog}
				<p>
					{#if catalog.last_success_at}
						Last copy <Hint text={dateTime(catalog.last_success_at)}
							><time datetime={catalog.last_success_at}>{ago(catalog.last_success_at)}</time></Hint
						>: {catalog.title_count?.toLocaleString()} titles, {catalog.season_count?.toLocaleString()}
						seasons.
					{:else}
						Not copied yet.
					{/if}
					{#if catalog.last_error_at && (!catalog.last_success_at || catalog.last_error_at > catalog.last_success_at)}
						<span class="error">The last attempt failed {ago(catalog.last_error_at)}: {catalog.last_error}</span>
					{/if}
					{#if catalog.requested_at}<span class="muted">A copy has been requested.</span>{/if}
				</p>
			{/if}
			<div class="row">
			<div class="field">
				<label for="refresh-hours">Copy every (hours)</label>
				<input id="refresh-hours" type="number" inputmode="numeric" min="1" max="168" step="1"
					bind:value={refreshHours} aria-describedby="refresh-hint" />
				<small id="refresh-hint" class="muted">1 to 168. After a failed copy the worker tries again within 30 minutes.</small>
			</div>
			</div>
			<div class="row">
				<button type="submit">Save</button>
				<button type="button" class="secondary" onclick={copyNow}
					disabled={!catalog?.configured || !!catalog?.requested_at}>Copy now</button>
			</div>
			<FeedbackLine {feedback} at="catalog" />
		</form>

		<form class="card stack" onsubmit={saveSignIn} aria-labelledby="sign-in-heading" data-feedback="sign-in">
			<h2 id="sign-in-heading">Sign-in</h2>
			<p class="muted">
				Two-factor login asks for a code from an authenticator app after the password. Members turn it on
				from their Account page. Someone who must have it but doesn't can only set it up until they do.
			</p>
			<div class="field">
				<label for="require-two-factor">Require two-factor login</label>
				<Select id="require-two-factor" bind:value={requireTwoFactor} options={[
					{ value: 'off', label: 'Off (members choose)' },
					{ value: 'managers', label: 'Managers' },
					{ value: 'everyone', label: 'Everyone' }
				]} />
			</div>
			{#if requireTwoFactor !== 'off' && !session.info?.two_factor_enabled}
				<p class="muted">Turn it on for your own account first (<a href="/account">Account</a>).</p>
			{/if}
			<div><button type="submit">Save</button></div>
			<FeedbackLine {feedback} at="sign-in" />
		</form>

		<NavigationSettings />

		<ContributionSettings />

		<LabelSettings />

		<BlockSettings />

		<ToolsSettings />

		<ForumSettings />

		<RequestSettings />

		{#if brand.info}<BrandingSettings />
			<ThemeSettings />{/if}

		<section class="card stack" aria-labelledby="profile-heading" data-feedback="profile">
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
		</section>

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
	{:else}
		<p class="error" role="alert">{error}</p>
	{/if}
</main>

<style>
	main {
		--page-width: 60rem;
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
</style>
