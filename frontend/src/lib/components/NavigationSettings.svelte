<script lang="ts">
	// Settings → Navigation: which header links show (setting nav.hidden).
	// Browse and My claims always show; the rest hide for everyone, managers included. Hiding a link
	// doesn't close its page, which still opens by URL.
	import { api, type NavItem } from '#lib/api.ts';
	import { brand } from '#lib/branding.svelte.ts';
	import { Feedback } from '#lib/feedback.svelte.ts';
	import FeedbackLine from '#lib/FeedbackLine.svelte';
	import { loadSession, session } from '#lib/session.svelte.ts';

	type Option = { key: NavItem; label: string; off?: string };

	const feedback = new Feedback();
	let loaded = $state(false);
	let hidden = $state<Set<NavItem>>(new Set());

	// Laid out as the header groups them; `off` says why a link isn't in the header anyway.
	const groups = $derived.by((): { label: string; options: Option[] }[] => {
		const info = session.info;
		return [
			{
				label: 'Browse',
				options: [
					{ key: 'suggestions', label: 'Suggestions' },
					{ key: 'requests', label: 'Requests',
						off: info?.requests_enabled ? undefined : 'shows once a source sends requests' }
				]
			},
			{
				label: 'Claims',
				options: [
					{ key: 'history', label: 'History' },
					{ key: 'contribution', label: 'Contribution',
						off: info?.contribution_enabled ? undefined : 'module off' }
				]
			},
			{
				label: 'Releases',
				options: [
					{ key: 'releases', label: 'All releases' },
					{ key: 'stats', label: 'Stats' }
				]
			},
			{
				label: 'Other',
				options: [
					{ key: 'lists', label: 'Lists' },
					{ key: 'forum', label: 'Forum', off: info?.forum_enabled ? undefined : 'module off' },
					{ key: 'tools', label: 'Tools', off: info?.tools_enabled ? undefined : 'module off' },
					{ key: 'docs', label: 'Docs', off: brand.info?.docs_url ? undefined : 'not served' }
				]
			}
		];
	});

	$effect(() => {
		api.group().then(
			(g) => {
				hidden = new Set(g.nav_hidden);
				loaded = true;
			},
			(e) => feedback.show('error', (e as Error).message)
		);
	});

	function toggle(key: NavItem, show: boolean) {
		const next = new Set(hidden);
		if (show) next.delete(key);
		else next.add(key);
		hidden = next;
	}

	function save(event: SubmitEvent) {
		event.preventDefault();
		feedback.run(async () => {
			hidden = new Set((await api.updateGroup({ nav_hidden: [...hidden] })).nav_hidden);
			await loadSession();
		}, 'Saved.');
	}
</script>

<form class="card stack" aria-labelledby="navigation-heading" onsubmit={save} {@attach feedback.track}>
	<div>
		<h2 id="navigation-heading">Navigation</h2>
		<p class="muted">
			The header links that show. Browse and My claims always show; hidden links are hidden for everyone,
			managers included. A hidden page still opens from a direct link.
		</p>
	</div>
	{#if loaded}
		<div class="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
			{#each groups as group (group.label)}
				<fieldset class="m-0 flex flex-col gap-1 border-0 p-0">
					<legend class="mb-1 p-0 text-sm font-semibold">{group.label}</legend>
					{#each group.options as option (option.key)}
						<label class="inline">
							<input
								type="checkbox"
								checked={!hidden.has(option.key)}
								onchange={(e) => toggle(option.key, e.currentTarget.checked)}
							/>
							{option.label}
							{#if option.off}<small class="text-(--subtle)">({option.off})</small>{/if}
						</label>
					{/each}
				</fieldset>
			{/each}
		</div>
		<div><button type="submit">Save</button></div>
		<FeedbackLine {feedback} />
	{/if}
</form>
