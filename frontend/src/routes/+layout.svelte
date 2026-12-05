<script lang="ts">
	import '../app.css';
	import favicon from '#lib/assets/favicon.svg';
	import tmdbLogo from '#lib/assets/tmdb-logo.svg';
	import AccountMenu from '#lib/components/AccountMenu.svelte';
	import Moon from '@lucide/svelte/icons/moon';
	import Sun from '@lucide/svelte/icons/sun';
	import * as Tooltip from '#lib/components/ui/tooltip/index.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api } from '#lib/api.ts';
	import { brand, loadBranding } from '#lib/branding.svelte.ts';
	import { applyAccountScheme, initScheme, rendered, toggleScheme } from '#lib/scheme.svelte.ts';
	import { applySheets, sheetsFor } from '#lib/sheets.ts';
	import { applySession, loadSession, session, setAppearance } from '#lib/session.svelte.ts';
	import TwoFactorSettings from '#lib/TwoFactorSettings.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let loadError = $state<string | null>(null);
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

	const PUBLIC_PATHS = ['/login', '/setup'];
	// One-time links work whether or not someone is signed in.
	const LINK_PREFIXES = ['/join/', '/reset/'];

	$effect(() => {
		initScheme();
		loadSession().catch((e) => (loadError = e.message));
		// Branding is cosmetic: if it fails, the built-in look stays.
		loadBranding().catch(() => {});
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

	const schemeLabel = $derived(rendered() === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');

	async function switchScheme() {
		const override = toggleScheme();
		if (!session.info?.user) return;
		try {
			const saved = await api.updateAppearance({ color_scheme: override });
			setAppearance({ theme_id: saved.theme_id, color_scheme: saved.color_scheme, css_url: saved.css_url });
		} catch {
			// Not saved to the account; this browser still shows the switch.
		}
	}

	// <body data-page="…">: a stable hook for custom CSS (docs/theming.md). The
	// route's first segment: browse, title, settings, account, login, …
	$effect(() => {
		document.body.dataset.page = page.route.id?.split('/')[1] || 'home';
	});

	// Route guard: setup first, then login, then the app.
	$effect(() => {
		if (!session.loaded || !session.info) return;
		const path = page.url.pathname;
		if (LINK_PREFIXES.some((p) => path.startsWith(p))) return;
		if (session.info.needs_setup) {
			if (path !== '/setup') goto('/setup', { replace: true });
		} else if (!session.info.user) {
			if (path !== '/login') goto('/login', { replace: true });
		} else if (PUBLIC_PATHS.includes(path) || path === '/') {
			goto('/browse', { replace: true });
		}
	});

	async function logout() {
		await api.logout();
		applySession(await api.session());
	}
</script>

<svelte:head>
	<link rel="icon" href={brand.info?.favicon_url ?? favicon} />
	<title>{brand.info?.site_name ?? session.info?.group_name ?? 'Enc0re'}</title>
</svelte:head>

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
		<header class="site-header">
			<a class="site-brand" href="/browse">
				{#if brand.info?.logo_url}<img src={brand.info.logo_url} alt="" height="28" />{/if}
				{brand.info?.site_name ?? (session.info.group_name || 'Enc0re')}
			</a>
			<nav class="site-nav" aria-label="Main">
				<a href="/browse" aria-current={page.url.pathname === '/browse' ? 'page' : undefined}
					>Browse</a
				>
				<a href="/suggestions" aria-current={page.url.pathname === '/suggestions' ? 'page' : undefined}
					>Suggestions</a
				>
				{#if session.info.requests_enabled}
					{@const open = session.info.requests_open}
					<a href="/requests" aria-current={page.url.pathname === '/requests' ? 'page' : undefined}
						>Requests{#if open}<span class="nav-count" title={`${open} open request${open === 1 ? '' : 's'}`}
								><span aria-hidden="true">{open}</span><span class="visually-hidden"
									>, {open} open</span
								></span
							>{/if}</a
					>
				{/if}
				<a href="/claims" aria-current={page.url.pathname === '/claims' ? 'page' : undefined}
					>My claims</a
				>
				<a href="/history" aria-current={page.url.pathname === '/history' ? 'page' : undefined}
					>History</a
				>
				<a href="/releases" aria-current={page.url.pathname.startsWith('/releases') ? 'page' : undefined}
					>Releases</a
				>
				<a href="/stats" aria-current={page.url.pathname === '/stats' ? 'page' : undefined}
					>Stats</a
				>
				{#if session.info.tools_enabled}
					{@const outdated = session.info.tools_acknowledgments ? session.info.tools_outdated : 0}
					{@const important = session.info.tools_acknowledgments ? session.info.tools_important_outdated : 0}
					<a href="/tools" aria-current={page.url.pathname === '/tools' ? 'page' : undefined}
						>Tools{#if outdated}<span class="nav-count" class:important={important > 0}
								title={important
									? `${important} important update${important === 1 ? '' : 's'} to confirm`
									: `${outdated} tool${outdated === 1 ? '' : 's'} to confirm`}
								><span aria-hidden="true">{outdated}</span><span class="visually-hidden"
									>, {outdated} not confirmed{important ? `, ${important} important` : ''}</span
								></span
							>{/if}</a
					>
				{/if}
				{#if session.info.forum_enabled}
					{@const unread = session.info.forum_unread}
					<a href="/forum" aria-current={page.url.pathname.startsWith('/forum') ? 'page' : undefined}
						>Forum{#if unread}<span class="nav-count" title={`${unread} topic${unread === 1 ? '' : 's'} with new posts`}
								><span aria-hidden="true">{unread}</span><span class="visually-hidden"
									>, {unread} with new posts</span
								></span
							>{/if}</a
					>
				{/if}
				{#if session.info.contribution_enabled}
					<a href="/contribution" aria-current={page.url.pathname === '/contribution' ? 'page' : undefined}
						>Contribution</a
					>
				{/if}
				{#if session.info.user.role === 'manager'}
					<a href="/members" aria-current={page.url.pathname === '/members' ? 'page' : undefined}
						>Members</a
					>
					<a href="/activity" aria-current={page.url.pathname === '/activity' ? 'page' : undefined}
						>Activity</a
					>
					<a href="/settings" aria-current={page.url.pathname === '/settings' ? 'page' : undefined}
						>Settings</a
					>
				{/if}
			</nav>
			<Tooltip.Provider delayDuration={300}>
				<Tooltip.Root>
					<Tooltip.Trigger>
						{#snippet child({ props })}
							<button {...props} class="icon site-scheme" onclick={switchScheme}>
								{#if rendered() === 'dark'}<Sun aria-hidden="true" />{:else}<Moon aria-hidden="true" />{/if}
								<span class="visually-hidden">{schemeLabel}</span>
							</button>
						{/snippet}
					</Tooltip.Trigger>
					<Tooltip.Content>{schemeLabel}</Tooltip.Content>
				</Tooltip.Root>
			</Tooltip.Provider>
			<AccountMenu username={session.info.user.username} avatarUrl={session.info.user.avatar_url}
				current={page.url.pathname === '/account'} onsignout={logout} />
		</header>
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

<!-- TMDB's terms require this notice wherever its data or images appear. -->
<footer class="site-footer" aria-label="Credits">
	<!-- TMDB's official logo (themoviedb.org/about/logos-attribution), kept smaller
	     than the site's own logo, unmodified. -->
	<a class="tmdb" href="https://www.themoviedb.org/" rel="noopener noreferrer" target="_blank">
		<img src={tmdbLogo} alt="TMDB" width="92" height="12" />
	</a>
	<p>
		<strong>Credits</strong> ? Movie and TV metadata and images come from TMDB. This product uses the TMDB API but is not endorsed
		or certified by TMDB.
	</p>
</footer>

<style>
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
	.contribution-notice p {
		margin: 0;
	}
	.contribution-notice button {
		padding: 0.15rem 0.6rem;
		font-size: var(--text-sm);
	}
	header {
		position: sticky;
		inset-block-start: 0;
		z-index: 20;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2) var(--space-4);
		padding: var(--space-3) var(--space-5);
		border-bottom: 1px solid var(--border);
		background: var(--surface);
	}
	.site-brand {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		font-weight: 650;
		color: var(--text);
		text-decoration: none;
	}
	.site-brand img {
		block-size: 28px;
		inline-size: auto;
		max-inline-size: 10rem;
		object-fit: contain;
	}
	nav {
		display: flex;
		gap: var(--space-1);
		flex: 1;
		overflow-x: auto;
		scrollbar-width: thin;
	}
	nav a {
		padding: 0.35rem 0.65rem;
		border-radius: var(--radius-sm);
		color: var(--muted);
		font-weight: 500;
		text-decoration: none;
		white-space: nowrap;
	}
	/* Tools: how many tools the member hasn't confirmed (stable hook .nav-count). */
	.nav-count {
		display: inline-block;
		min-inline-size: 1.3em;
		margin-inline-start: 0.35em;
		padding: 0 0.35em;
		border-radius: 999px;
		background: var(--row);
		color: var(--text);
		font-size: var(--text-xs);
		font-weight: 600;
		line-height: 1.5;
		text-align: center;
	}
	.nav-count.important {
		background: var(--danger);
		color: var(--bg);
	}
	nav a:hover {
		color: var(--text);
		background: var(--row);
	}
	nav a[aria-current='page'] {
		color: var(--text);
		background: var(--raised);
		box-shadow: inset 0 -2px 0 var(--accent);
	}
	/* Narrow screens: the nav takes its own row under the brand, wrapping
	   rather than scrolling so every page stays in sight. */
	@media (width < 56rem) {
		nav {
			order: 1;
			flex-basis: 100%;
			flex-wrap: wrap;
			overflow-x: visible;
		}
		.site-brand {
			margin-inline-end: auto;
		}
	}
	/* A shadcn tooltip trigger (data-slot), so the global button styles don't apply. */
	button.icon {
		display: grid;
		place-items: center;
		padding: 0.35rem;
		border: 1px solid transparent;
		border-radius: var(--radius-lg);
		background: transparent;
		color: var(--muted);
		cursor: pointer;
	}
	button.icon:hover {
		color: var(--text);
		border-color: var(--border);
	}
	button.icon :global(svg) {
		inline-size: 1.25rem;
		block-size: 1.25rem;
		stroke-width: 1.8;
	}
	.site-footer {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: var(--space-2) var(--space-4);
		padding: var(--space-4) var(--space-5);
		border-top: 1px solid var(--border);
		font-size: var(--text-xs);
		color: var(--subtle);
	}
	.site-footer p {
		margin: 0;
		max-inline-size: 60ch;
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
</style>
