<script lang="ts">
	import '../app.css';
	import favicon from '#lib/assets/favicon.svg';
	import tmdbLogo from '#lib/assets/tmdb-logo.svg';
	import Avatar from '#lib/Avatar.svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api } from '#lib/api.ts';
	import { brand, loadBranding } from '#lib/branding.svelte.ts';
	import { applyAccountScheme, initScheme, rendered, toggleScheme } from '#lib/scheme.svelte.ts';
	import { applySheets, sheetsFor } from '#lib/sheets.ts';
	import { applySession, loadSession, session, setAppearance } from '#lib/session.svelte.ts';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let loadError = $state<string | null>(null);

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
	<title>{brand.info?.site_name ?? session.info?.group_name ?? 'Claims'}</title>
</svelte:head>

{#if loadError}
	<main class="center">
		<p class="error">Could not reach the server: {loadError}</p>
	</main>
{:else if !session.loaded}
	<main class="center"><p class="muted">Loading…</p></main>
{:else}
	{#if session.info?.user}
		<header class="site-header">
			<a class="site-brand" href="/browse">
				{#if brand.info?.logo_url}<img src={brand.info.logo_url} alt="" height="28" />{/if}
				{brand.info?.site_name ?? (session.info.group_name || 'Claims')}
			</a>
			<nav class="site-nav" aria-label="Main">
				<a href="/browse" aria-current={page.url.pathname === '/browse' ? 'page' : undefined}
					>Browse</a
				>
				<a href="/suggestions" aria-current={page.url.pathname === '/suggestions' ? 'page' : undefined}
					>Suggestions</a
				>
				<a href="/claims" aria-current={page.url.pathname === '/claims' ? 'page' : undefined}
					>My claims</a
				>
				<a href="/history" aria-current={page.url.pathname === '/history' ? 'page' : undefined}
					>History</a
				>
				{#if session.info.user.role === 'manager'}
					<a href="/releases" aria-current={page.url.pathname.startsWith('/releases') ? 'page' : undefined}
						>Releases</a
					>
					<a href="/members" aria-current={page.url.pathname === '/members' ? 'page' : undefined}
						>Members</a
					>
					<a href="/settings" aria-current={page.url.pathname === '/settings' ? 'page' : undefined}
						>Settings</a
					>
				{/if}
			</nav>
			<button class="icon" onclick={switchScheme} title="Switch colour scheme">
				{#if rendered() === 'dark'}
					<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.5" /><path
							d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8"
						/></svg>
					<span class="visually-hidden">Switch to light theme</span>
				{:else}
					<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z" /></svg>
					<span class="visually-hidden">Switch to dark theme</span>
				{/if}
			</button>
			<a class="user site-account" href="/account" title="Your account and appearance"
				aria-current={page.url.pathname === '/account' ? 'page' : undefined}
				><Avatar url={session.info.user.avatar_url} name={session.info.user.username} size={26} /><span
					>{session.info.user.username}</span
				></a>
			<button class="secondary" onclick={logout}>Sign out</button>
		</header>
	{/if}
	{@render children()}
{/if}

<!-- TMDB's terms require this notice wherever its data or images appear. -->
<footer class="site-footer">
	<!-- TMDB's official logo (themoviedb.org/about/logos-attribution), kept smaller
	     than the site's own logo, unmodified. -->
	<a class="tmdb" href="https://www.themoviedb.org/" rel="noopener noreferrer" target="_blank">
		<img src={tmdbLogo} alt="TMDB" width="92" height="12" />
	</a>
	<p>
		Movie and TV metadata and images come from TMDB. This product uses the TMDB API but is not endorsed
		or certified by TMDB.
	</p>
</footer>

<style>
	header {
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
	a.user {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		color: var(--muted);
		text-decoration: none;
	}
	a.user:hover,
	a.user[aria-current='page'] {
		color: var(--text);
		text-decoration: underline;
		text-underline-offset: 0.2em;
	}
	nav a {
		padding: 0.35rem 0.65rem;
		border-radius: var(--radius-sm);
		color: var(--muted);
		font-weight: 500;
		text-decoration: none;
		white-space: nowrap;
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
	/* Narrow screens: the nav takes its own scrollable row under the brand. */
	@media (width < 56rem) {
		nav {
			order: 1;
			flex-basis: 100%;
		}
		.site-brand {
			margin-inline-end: auto;
		}
	}
	button.icon {
		display: grid;
		place-items: center;
		padding: 0.35rem;
		border-color: transparent;
		background: transparent;
		color: var(--muted);
	}
	button.icon:hover {
		color: var(--text);
		border-color: var(--border);
	}
	button.icon svg {
		inline-size: 1.25rem;
		block-size: 1.25rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.8;
		stroke-linecap: round;
		stroke-linejoin: round;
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
