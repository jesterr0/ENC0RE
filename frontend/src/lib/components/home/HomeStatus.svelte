<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';
	// "My status" on the home page: the member's active claims (soonest expiry
	// first), their contribution standing when that module is on, and the tools
	// they haven't confirmed. Stable hooks for custom CSS: .home-status.
	import { api, type ClaimInfo, type ContributionMember } from '#lib/api.ts';
	import ContributionStatus from '#lib/ContributionStatus.svelte';
	import { ago, dateTime } from '#lib/format.ts';
	import { session } from '#lib/session.svelte.ts';
	import { navShown } from './nav.ts';
	import ClaimPoster from '#lib/ClaimPoster.svelte';

	const SHOWN = 5;
	let claims = $state<ClaimInfo[] | null>(null);
	let contribution = $state<ContributionMember | null>(null);

	const info = $derived(session.info);
	const showContribution = $derived(!!info?.contribution_enabled && navShown('contribution'));
	const toolsToConfirm = $derived(
		info?.tools_enabled && info.tools_acknowledgments && navShown('tools') ? info.tools_outdated : 0
	);

	$effect(() => {
		let cancelled = false;
		api.myClaims().then(
			(r) => {
				if (!cancelled) claims = r;
			},
			() => {
				if (!cancelled) claims = [];
			}
		);
		return () => {
			cancelled = true;
		};
	});

	$effect(() => {
		contribution = null;
		if (!showContribution) return;
		let cancelled = false;
		api.myContribution().then(
			(r) => {
				if (!cancelled) contribution = r;
			},
			() => {}
		);
		return () => {
			cancelled = true;
		};
	});

	const season = (c: ClaimInfo) => (c.season_number === null ? '' : ` · S${c.season_number}`);
</script>

<section class="home-status card grid content-start gap-3" aria-labelledby="home-status-heading">
	<div class="flex items-baseline justify-between gap-3">
		<h2 id="home-status-heading" class="m-0 text-(length:--text-base)">My status</h2>
		<a href="/claims">My claims</a>
	</div>

	{#if claims === null}
		<p class="muted m-0">Loading…</p>
	{:else if claims.length === 0}
		<p class="muted m-0">No active claims. <a href="/browse">Find something to claim.</a></p>
	{:else}
		<p class="m-0 text-(length:--text-sm) text-(--muted)">
			{claims.length} active {claims.length === 1 ? 'claim' : 'claims'}{#if claims.some((c) => c.expiring_soon)}, {claims.filter(
					(c) => c.expiring_soon
				).length} expiring soon{/if}
		</p>
		<ul class="m-0 grid list-none gap-1.5 p-0" role="list">
			{#each claims.slice(0, SHOWN) as c (c.id)}
				<li class="flex items-center gap-3">
					<ClaimPoster path={c.poster_path} size="sm" />
					<span class="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
						<span class="min-w-0">
							<a href={`/title/${c.media_type}/${c.tmdb_id}`}>{c.title}{season(c)}</a>
							<span class="text-(--muted)">· {c.variant_label}</span>
						</span>
						{#if c.expires_at}
							<Hint text={dateTime(c.expires_at)}><time
								class={[
									'text-(length:--text-sm)',
									c.expiring_soon ? 'font-semibold text-(--danger)' : 'text-(--subtle)'
								]}
								datetime={c.expires_at}
							>
								{#if c.expiring_soon}<span class="visually-hidden">Expiring soon: </span>{/if}expires {ago(c.expires_at)}
							</time></Hint>
						{/if}
					</span>
				</li>
			{/each}
		</ul>
		{#if claims.length > SHOWN}
			<a class="text-(length:--text-sm)" href="/claims">All {claims.length} claims</a>
		{/if}
	{/if}

	{#if contribution}
		<div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t border-(--border) pt-3">
			<span>
				<a href="/contribution">Contribution</a>:
				<strong>{contribution.summary.active_points}</strong>
				{#if contribution.minimum !== null}<span class="text-(--muted)">of {contribution.minimum} needed</span>{/if}
			</span>
			<ContributionStatus status={contribution.summary.status} />
		</div>
	{/if}

	{#if toolsToConfirm > 0}
		<div class="border-t border-(--border) pt-3">
			<a href="/tools">{toolsToConfirm} {toolsToConfirm === 1 ? 'tool' : 'tools'} to confirm</a>
			{#if info && info.tools_important_outdated > 0}
				<span class="font-semibold text-(--danger)">· {info.tools_important_outdated} important</span>
			{/if}
		</div>
	{/if}
</section>
