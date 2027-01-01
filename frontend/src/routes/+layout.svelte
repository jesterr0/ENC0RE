<script lang="ts">
	import '../app.css';
	import tmdbLogo from '#lib/assets/tmdb-logo.svg';
	import SiteHeader from '#lib/components/SiteHeader.svelte';
	import * as Tooltip from '#lib/components/ui/tooltip/index.ts';
	import { attention, watchAttention } from '#lib/attention.svelte.ts';
	import { isStaff } from '#lib/permissions.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api } from '#lib/api.ts';
	import { brand, cachedSiteName, loadBranding } from '#lib/branding.svelte.ts';
	import { applyAccountScheme, initScheme } from '#lib/scheme.svelte.ts';
	import { applySheets, sheetsFor } from '#lib/sheets.ts';
	import { applySession, loadSession, session } from '#lib/session.svelte.ts';
	import Snow from '#lib/Snow.svelte';
	import { snowing } from '#lib/seasonal.ts';
	import { returnPath } from '#lib/returnPath.ts';
	import TwoFactorSettings from '#lib/TwoFactorSettings.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let loadError = $state<string | null>(null);
	let coreVersion = $state<Awaited<ReturnType<typeof api.version>> | null>(null);
	// Contribution notice (decision 0004): shown once per status change until dismissed.
	let contributionNotice = $state<'at_risk' | 'below' | null>(null);

	$effect(() => {
		contributionNotice = null;
		if (!session.info?.user || !session.info.contribution_enabled) return;
		api.myContribution().then(
			(m) => (contributionNotice = m.notice?.status ?? null),
			() => {}
		);
	});

	function dismissNotice() {
		contributionNotice = null;
		api.dismissContributionNotice().catch(() => {});
	}

	// Staff: counts and source problems, for the header and the Review tab.
	const staff = $derived(isStaff(session.info?.user?.role) && !session.info?.two_factor_setup_required);
	$effect(() => (staff ? watchAttention() : undefined));
	// Dismissing hides the notice in this tab until the problems change; the count stays.
	const problems = $derived(attention.info?.problems.map((p) => `${p.source}: ${p.message}`).join('; ') ?? '');
	let dismissedProblems = $state('');
	$effect(() => {
		// Solved: the same problem coming back is news again.
		if (attention.info && !problems) dismissedProblems = '';
	});

	// Seasonal snow: the site's setting, unless this member turned it off.
	const snow = $derived(
		!!brand.info &&
			snowing(brand.info.seasonal, new Date()) &&
			session.info?.appearance?.seasonal_effects !== false
	);

	const PUBLIC_PATHS = ['/login', '/setup'];
	// One-time links work whether or not someone is signed in.
	const LINK_PREFIXES = ['/join/', '/reset/'];

	$effect(() => {
		initScheme();
		loadSession().catch((e) => (loadError = e.message));
		// Branding is cosmetic: if it fails, the built-in look stays.
		loadBranding().catch(() => {});
	});

	// Only the footer shows the version, and only to members.
	$effect(() => {
		if (session.info?.user) api.version().then((version) => (coreVersion = version), () => {});
	});

	// Theme stylesheets follow branding and the member's own choices. Until both
	// load, the slots keep the URLs app.html restored from the last visit.
	$effect(() => {
		if (brand.info && session.loaded) applySheets(sheetsFor(brand.info, session.info));
	});

	// A signed-in member's scheme comes from their account, on every device.
	$effect(() => {
		const appearance = session.info?.user ? session.info.appearance : null;
		if (appearance) applyAccountScheme(appearance.color_scheme);
	});

	// <body data-page="…">: a stable hook for custom CSS (docs/operating/theming.md). The
	// route's first segment: browse, title, settings, account, login, …
	$effect(() => {
		document.body.dataset.page = page.route.id?.split('/')[1] || 'home';
	});

	// Route guard: setup first, then login, then the app (home).
	$effect(() => {
		if (!session.loaded || !session.info) return;
		const path = page.url.pathname;
		if (LINK_PREFIXES.some((p) => path.startsWith(p))) return;
		if (session.info.needs_setup) {
			if (path !== '/setup') goto('/setup', { replace: true });
		} else if (!session.info.user) {
			if (path !== '/login') goto('/login', { replace: true });
		} else if (PUBLIC_PATHS.includes(path)) {
			const next = path === '/login' && returnPath(page.url);
			if (next) location.replace(next);
			else goto('/', { replace: true });
		}
	});

	async function logout() {
		await api.logout();
		applySession(await api.session());
	}
</script>

<svelte:head>
	<!-- Until branding loads, app.html's icon (the group's, via /api/branding/favicon) stays. -->
	{#if brand.info}<link rel="icon" href={brand.info.favicon_url ?? '/favicon.svg'} />{/if}
	<title>{brand.info?.site_name ?? session.info?.group_name ?? cachedSiteName() ?? 'Loading…'}</title>
</svelte:head>

<!-- Every hover hint (Hint.svelte) shares this provider: one delay, and moving
     between hints shows the next at once. -->
<Tooltip.Provider delayDuration={300}>
{#if loadError}
	<main class="center">
		<p class="error">Could not reach the server: {loadError}</p>
	</main>
{:else if !session.loaded}
	<main class="center"><p class="muted">Loading…</p></main>
{:else if session.info?.user && session.info.two_factor_setup_required}
	<!-- The group requires two-factor of this member: nothing else is open until it's on. -->
	<main class="two-factor-gate stack">
		<h1>Set up two-factor login</h1>
		<p>
			{brand.info?.site_name ?? (session.info.group_name || 'This group')} requires two-factor login for
			your account. Set it up to continue; it takes about a minute with an authenticator app on your phone.
		</p>
		<section class="card stack" aria-label="Two-factor login">
			<TwoFactorSettings ondone={() => loadSession().catch((e) => (loadError = e.message))} />
		</section>
		<p class="muted">Signed in as {session.info.user.username}. <button type="button" class="secondary"
			onclick={logout}>Sign out</button></p>
	</main>
{:else}
	{#if session.info?.user}
		<SiteHeader onsignout={logout} />
		{#if problems && problems !== dismissedProblems}
			<div class="contribution-notice problem-notice" role="status">
				<p>
					<strong>Releases may be missed.</strong> {problems}.
					<a href="/settings/overview">See the overview</a>
				</p>
				<button type="button" class="secondary small" onclick={() => (dismissedProblems = problems)}>Dismiss</button>
			</div>
		{/if}
		{#if contributionNotice}
			<div class="contribution-notice" role="status">
				<p>
					{contributionNotice === 'below'
						? 'Your active contribution points are below the group’s minimum.'
						: 'Your contribution is at risk: points falling off soon will take you below the minimum.'}
					<a href="/contribution">See your contribution</a>
				</p>
				<button type="button" class="secondary small" onclick={dismissNotice}>Dismiss</button>
			</div>
		{/if}
	{/if}
	{@render children()}
{/if}
</Tooltip.Provider>

{#if snow}<Snow />{/if}

<!-- TMDB's terms require this notice wherever its data or images appear: only
     members see those. Signed out, nothing here names the software. -->
{#if session.info?.user}
<footer class="site-footer">
	<!-- TMDB's official logo (themoviedb.org/about/logos-attribution), kept smaller
	     than the site's own logo, unmodified. -->
	<a class="tmdb" href="https://www.themoviedb.org/" rel="noopener noreferrer" target="_blank">
		<img src={tmdbLogo} alt="TMDB" width="92" height="12" style="width: 92px; height: auto" />
	</a>
	<p>
		<strong>Credits</strong> · Movie and TV metadata and images come from TMDB. This product uses the TMDB API but is not endorsed
		or certified by TMDB.
	</p>
	{#if coreVersion}
		<span class="core-version">
			Enc0re v{coreVersion.version}
			{#if coreVersion.revision}
				· {coreVersion.revision.slice(0, 12)}{coreVersion.modified ? ' (modified)' : ''}
			{/if}
		</span>
	{/if}
</footer>
{/if}

<style>
	@layer components {
		.two-factor-gate {
			max-width: 32rem;
			margin: 3rem auto;
			padding: 0 1rem;
		}
		.two-factor-gate h1,
		.two-factor-gate > p {
			margin: 0;
		}
		.contribution-notice {
			display: flex;
			flex-wrap: wrap;
			gap: 0.75rem;
			align-items: center;
			justify-content: space-between;
			max-width: var(--page-width, 60rem);
			margin: 0.75rem auto 0;
			padding: 0.5rem 1rem;
			border-left: 4px solid var(--danger);
			background: var(--surface);
		}
		.problem-notice strong {
			color: var(--danger);
		}
		.contribution-notice p {
			margin: 0;
		}
		.contribution-notice button {
			padding: 0.15rem 0.6rem;
			font-size: var(--text-sm);
		}
		.site-footer {
			margin-block-start: auto;
			display: flex;
			align-items: center;
			flex-wrap: wrap;
			gap: var(--space-2) var(--space-4);
			padding: var(--space-4) var(--space-5);
			border-top: 1px solid var(--border);
			font-size: var(--text-xs);
			color: var(--subtle);
		}
		@media (width < 48rem) {
			.site-footer { padding: var(--space-3); }
		}
		.site-footer p {
			margin: 0;
			max-inline-size: 60ch;
		}
		.core-version {
			margin-inline-start: auto;
			white-space: nowrap;
		}
		.tmdb {
			display: inline-flex;
			line-height: 0;
		}
		.center {
			display: grid;
			place-items: center;
			min-height: 60vh;
		}
	}
</style>
