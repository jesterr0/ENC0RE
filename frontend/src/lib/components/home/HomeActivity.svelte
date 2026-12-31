<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// "Recent activity" on the home page: the newest releases, or the group's newest
	// claims (everyone's, as History shows them). A tab hides when its page is hidden
	// from members in Settings → Navigation. Stable hooks: .home-activity.
	import { api, type ClaimInfo, type ReleaseItem } from '#lib/api.ts';
	import { ago, dateTime } from '#lib/format.ts';
	import MemberName from '#lib/MemberName.svelte';
	import { releaseLine } from '#lib/releases.ts';
	import SeenBadges from '#lib/SeenBadges.svelte';
	import Segmented from '../Segmented.svelte';
	import { navShown } from './nav.ts';
	import ClaimPoster from '#lib/ClaimPoster.svelte';

	type Tab = 'releases' | 'claims';
	const COUNT = 8;
	const VERB = { active: 'claimed', completed: 'completed', canceled: 'canceled', expired: 'let expire' } as const;

	const tabs = $derived(
		[
			navShown('releases') && { value: 'releases' as const, label: 'Releases' },
			navShown('history') && { value: 'claims' as const, label: 'Claims' }
		].filter((t): t is { value: Tab; label: string } => !!t)
	);
	let chosen = $state<Tab>('releases');
	const tab = $derived(tabs.some((t) => t.value === chosen) ? chosen : (tabs[0]?.value ?? null));

	let releases = $state<ReleaseItem[] | null>(null);
	let sources = $state<{ name: string; label: string }[]>([]);
	let claims = $state<ClaimInfo[] | null>(null);
	let failed = $state(false);

	$effect(() => {
		if (tab !== 'releases' || releases) return;
		api.releases(new URLSearchParams({ page_size: String(COUNT) })).then(
			(r) => ([releases, sources] = [r.items, r.sources]),
			() => (failed = true)
		);
	});

	$effect(() => {
		if (tab !== 'claims' || claims) return;
		api.history(new URLSearchParams({ everyone: 'true', page_size: String(COUNT) })).then(
			(r) => (claims = r.items),
			() => (failed = true)
		);
	});

	const season = (n: number | null) => (n === null ? '' : ` · S${n}`);
</script>

{#if tab}
	<section class="home-activity card grid content-start gap-3" aria-labelledby="home-activity-heading">
		<div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
			<h2 id="home-activity-heading" class="m-0 text-(length:--text-base)">Recent activity</h2>
			{#if tabs.length > 1}
				<Segmented value={tab} options={tabs} label="Activity" onchange={(v) => (chosen = v)} />
			{/if}
		</div>

		{#if failed}
			<p class="error m-0">Could not load the activity.</p>
		{:else if tab === 'releases'}
			{#if releases === null}
				<p class="muted m-0">Loading…</p>
			{:else if releases.length === 0}
				<p class="muted m-0">No releases yet.</p>
			{:else}
				<ul class="m-0 grid list-none gap-3 p-0" role="list">
					{#each releases as r (r.id)}
						{@const when = r.published_at ?? r.first_seen_at}
						<li class="grid gap-0.5">
							<div class="flex flex-wrap items-baseline justify-between gap-x-4">
								<a class="min-w-0" href={`/title/${r.media_type}/${r.tmdb_id}`}>{r.title}{season(r.season_number)}</a>
								<Hint text={dateTime(when)}><time class="text-(length:--text-sm) text-(--subtle)" datetime={when}>
									{ago(when)}
								</time></Hint>
							</div>
							<strong class="release-line text-(length:--text-sm)">{releaseLine(r)}</strong>
							<SeenBadges {sources} seen={r.seen_on} />
						</li>
					{/each}
				</ul>
				{#if navShown('releases')}<a class="text-(length:--text-sm)" href="/releases">All releases</a>{/if}
			{/if}
		{:else if claims === null}
			<p class="muted m-0">Loading…</p>
		{:else if claims.length === 0}
			<p class="muted m-0">No claims yet.</p>
		{:else}
			<ul class="m-0 grid list-none gap-2 p-0" role="list">
				{#each claims as c (c.id)}
					{@const when = c.closed_at ?? c.created_at}
					<li class="flex items-center gap-3">
						<ClaimPoster path={c.poster_path} size="sm" />
						<span class="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
							<span class="min-w-0">
								<MemberName name={c.member} size={16} />
								<span class="text-(--muted)">{VERB[c.state]}</span>
								<a href={`/title/${c.media_type}/${c.tmdb_id}`}>{c.title}{season(c.season_number)}</a>
								<span class="text-(--muted)">· {c.variant_label}</span>
							</span>
							<Hint text={dateTime(when)}><time class="text-(length:--text-sm) text-(--subtle)" datetime={when}>
								{ago(when)}
							</time></Hint>
						</span>
					</li>
				{/each}
			</ul>
			<a class="text-(length:--text-sm)" href="/history?everyone=true">All claims</a>
		{/if}
	</section>
{/if}
