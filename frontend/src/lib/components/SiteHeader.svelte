<script lang="ts">
	import { isAdmin, isStaff } from '#lib/permissions.ts';
	import Hint from '#lib/components/Hint.svelte';
	// The signed-in header: brand, the main navigation grouped into menus, the
	// scheme switch and the account menu. From 64rem the groups are drop-down
	// menus in one row; below that a menu button opens them in a side drawer, so
	// the header never scrolls sideways.
	// Stable hooks for custom CSS (docs/operating/theming.md): .site-header, .site-brand,
	// .site-nav, .site-nav-menu, .site-menu-button, .site-drawer, .site-scheme, .nav-count,
	// .site-search (TitleSearch), .site-search-link (phones).
	import AccountMenu from '#lib/components/AccountMenu.svelte';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';
	import * as Sheet from '#lib/components/ui/sheet/index.ts';
	import * as Tooltip from '#lib/components/ui/tooltip/index.ts';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import Inbox from '@lucide/svelte/icons/inbox';
	import Menu from '@lucide/svelte/icons/menu';
	import Moon from '@lucide/svelte/icons/moon';
	import SearchIcon from '@lucide/svelte/icons/search';
	import TitleSearch from '#lib/components/TitleSearch.svelte';
	import Sun from '@lucide/svelte/icons/sun';
	import { afterNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type InboxCounts, type NavItem as HideableItem } from '#lib/api.ts';
	import { brand } from '#lib/branding.svelte.ts';
	import { inboxUpdates } from '#lib/inbox.svelte.ts';
	import { rendered, toggleScheme } from '#lib/scheme.svelte.ts';
	import { session, setAppearance } from '#lib/session.svelte.ts';

	let { onsignout }: { onsignout: () => void } = $props();

	/** A count badge: n, how many of those are important, its tooltip and its screen-reader text. */
	type Count = { n: number; important: number; title: string; sr: string };
	/** external: served outside the app (the guide), so it needs a full page load. */
	type NavLink = { href: string; label: string; current: boolean; count?: Count; external?: boolean };
	type NavGroup = {
		label: string;
		links: NavLink[];
		/** A submenu at the end of the group. */
		sub?: { label: string; links: NavLink[] };
		/** Pages that belong to the group without a link of their own (a title page under Browse). */
		alsoCurrent?: boolean;
	};
	type NavItem = ({ kind: 'link' } & NavLink) | ({ kind: 'group' } & NavGroup);

	const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
	let inboxCounts = $state<InboxCounts | null>(null);
	const inboxTotal = $derived((inboxCounts?.unread ?? 0) + (inboxCounts?.pending_removals ?? 0));
	const inboxLabel = $derived([
		'Inbox',
		...(inboxCounts?.unread ? [plural(inboxCounts.unread, 'unread notice')] : []),
		...(inboxCounts?.pending_removals ? [plural(inboxCounts.pending_removals, 'pending removal request')] : [])
	].join(', '));

	$effect(() => {
		if (!session.info?.user) return;
		void inboxUpdates.revision;
		let request: AbortController | undefined;
		function refresh() {
			request?.abort();
			const controller = new AbortController();
			request = controller;
			api.inboxCounts(controller.signal).then((counts) => {
				if (!controller.signal.aborted) inboxCounts = counts;
			}, () => {});
		}
		refresh();
		const timer = window.setInterval(refresh, 60_000);
		window.addEventListener('focus', refresh);
		return () => {
			window.removeEventListener('focus', refresh);
			window.clearInterval(timer);
			request?.abort();
		};
	});

	const items = $derived.by((): NavItem[] => {
		const info = session.info;
		if (!info?.user) return [];
		const path = page.url.pathname;
		// Links a manager hid (Settings → Navigation), for everyone including managers.
		const hidden = new Set<HideableItem>(info.nav_hidden);
		const shown = (key: HideableItem) => !hidden.has(key);
		const at = (href: string) => path === href;
		const under = (href: string) => path === href || path.startsWith(`${href}/`);
		const link = (href: string, label: string, current = at(href), count?: Count): NavLink => ({
			href,
			label,
			current,
			count
		});

		const requests = info.requests_open
			? { n: info.requests_open, important: 0, title: plural(info.requests_open, 'open request'),
				sr: `${info.requests_open} open` }
			: undefined;
		const unread = info.forum_unread
			? { n: info.forum_unread, important: 0, title: `${plural(info.forum_unread, 'topic')} with new posts`,
				sr: `${info.forum_unread} with new posts` }
			: undefined;
		const resetRequests = info.reset_requests
			? { n: info.reset_requests, important: 0,
				title: plural(info.reset_requests, 'password reset request'),
				sr: `${info.reset_requests} password reset ${info.reset_requests === 1 ? 'request' : 'requests'}` }
			: undefined;
		const outdated = info.tools_acknowledgments ? info.tools_outdated : 0;
		const important = info.tools_acknowledgments ? info.tools_important_outdated : 0;
		const tools = outdated
			? { n: outdated, important,
				title: important ? `${plural(important, 'important update')} to confirm` : `${plural(outdated, 'tool')} to confirm`,
				sr: `${outdated} not confirmed${important ? `, ${important} important` : ''}` }
			: undefined;

		const list: NavItem[] = [
			{
				kind: 'group',
				label: 'Browse',
				alsoCurrent: path.startsWith('/title/') || path === '/search',
				links: [
					link('/browse', 'Titles'),
					...(shown('suggestions') ? [link('/suggestions', 'Suggestions')] : []),
					...(info.requests_enabled && shown('requests')
						? [link('/requests', 'Requests', at('/requests'), requests)]
						: [])
				]
			},
			{
				kind: 'group',
				label: 'Claims',
				links: [
					link('/claims', 'My claims'),
					...(shown('history') ? [link('/history', 'History')] : []),
					...(info.contribution_enabled && shown('contribution') ? [link('/contribution', 'Contribution')] : [])
				]
			},
			{
				kind: 'group',
				label: 'Releases',
				links: [
					...(shown('releases') ? [link('/releases', 'All releases')] : []),
					...(shown('stats') ? [link('/stats', 'Stats')] : [])
				]
			}
		];
		if (shown('lists')) list.push({ kind: 'link', ...link('/lists', 'Lists', under('/lists')) });
		if (info.forum_enabled && shown('forum')) list.push({ kind: 'link', ...link('/forum', 'Forum', under('/forum'), unread) });
		if (info.tools_enabled && shown('tools')) list.push({ kind: 'link', ...link('/tools', 'Tools', at('/tools'), tools) });
		// The guide (ENC0RE_DOCS_PATH) when this server serves it.
		const docs = brand.info?.docs_url;
		if (docs && shown('docs')) list.push({ kind: 'link', ...link(docs, 'Docs', false), external: true });
		if (isStaff(info.user.role)) {
			list.push({
				kind: 'group',
				label: 'Manage',
				links: [
					link('/settings/overview', 'Overview'),
					link('/members', 'Members', at('/members'), resetRequests),
					link('/activity', 'Activity'),
					link(isAdmin(info.user.role) ? '/settings' : '/settings/moderation', 'Settings')
				],
				sub: {
					label: 'Releases',
					links: [
						link('/releases/review', 'Review'),
						link('/releases/requests', 'Unmatched requests'),
						link('/releases/sources', 'Sources'),
						link('/releases/deliveries', 'Deliveries')
					]
				}
			});
		}
		// A group left with one link is that link, under the group's name; an empty one goes.
		return list.flatMap((item): NavItem[] => {
			if (item.kind === 'link' || item.sub || item.links.length > 1) return [item];
			const [only] = item.links;
			if (!only) return [];
			return [{ kind: 'link', ...only, label: item.label, current: only.current || Boolean(item.alsoCurrent) }];
		});
	});

	function groupLinks(g: NavGroup): NavLink[] {
		return [...g.links, ...(g.sub?.links ?? [])];
	}

	function groupCurrent(g: NavGroup): boolean {
		return Boolean(g.alsoCurrent) || groupLinks(g).some((l) => l.current);
	}

	/** A group's trigger carries the sum of the counts inside it. */
	function groupCount(g: NavGroup): Count | undefined {
		const counts = groupLinks(g).flatMap((l) => (l.count ? [l.count] : []));
		if (!counts.length) return undefined;
		return {
			n: counts.reduce((sum, c) => sum + c.n, 0),
			important: counts.reduce((sum, c) => sum + c.important, 0),
			title: counts.map((c) => c.title).join('; '),
			sr: counts.map((c) => c.sr).join(', ')
		};
	}

	const schemeLabel = $derived(rendered() === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');

	async function switchScheme() {
		const override = toggleScheme();
		if (!session.info?.user) return;
		try {
			const saved = await api.updateAppearance({ color_scheme: override });
			setAppearance({
				theme_id: saved.theme_id,
				color_scheme: saved.color_scheme,
				css_url: saved.css_url,
				seasonal_effects: saved.seasonal_effects,
				time_zone: saved.time_zone,
				date_format: saved.date_format
			});
		} catch {
			// Not saved to the account; this browser still shows the switch.
		}
	}

	let drawerOpen = $state(false);
	afterNavigate(() => (drawerOpen = false));

	// Shared looks. Top-level links and menu buttons: the current page's entry is
	// raised with an accent underline.
	const topItem =
		'inline-flex items-center gap-1 rounded-sm px-[0.65rem] py-[0.35rem] font-medium whitespace-nowrap text-(--muted) no-underline outline-none cursor-pointer hover:bg-(--row) hover:text-(--text) focus-visible:ring-3 focus-visible:ring-ring/50 data-[state=open]:bg-(--row) data-[state=open]:text-(--text) aria-[current=page]:bg-(--raised) aria-[current=page]:text-(--text) aria-[current=page]:shadow-[inset_0_-2px_0_var(--accent)] data-current:bg-(--raised) data-current:text-(--text) data-current:shadow-[inset_0_-2px_0_var(--accent)]';
	const menuItem =
		'no-underline text-inherit justify-between gap-4 aria-[current=page]:font-semibold aria-[current=page]:shadow-[inset_2px_0_0_var(--accent)]';
	const drawerLink =
		'flex items-center justify-between gap-3 rounded-md px-3 py-2 text-(--text) no-underline hover:bg-(--row) aria-[current=page]:bg-(--row) aria-[current=page]:font-semibold aria-[current=page]:shadow-[inset_2px_0_0_var(--accent)]';
	const iconButton =
		'grid size-9 shrink-0 cursor-pointer place-items-center rounded-lg border border-transparent text-(--muted) outline-none hover:border-(--border) hover:text-(--text) focus-visible:ring-3 focus-visible:ring-ring/50 [&_svg]:size-5 [&_svg]:stroke-[1.8]';
</script>

{#snippet badge(c: Count)}
	<Hint text={c.title}><span
		class={[
			'nav-count inline-block min-w-[1.3em] rounded-full px-[0.35em] text-center text-xs leading-normal font-semibold',
			c.important ? 'important bg-(--danger) text-(--bg)' : 'bg-(--row) text-(--text) ring-1 ring-(--border) ring-inset'
		]}
		><span aria-hidden="true">{c.n}</span><span class="visually-hidden">, {c.sr}</span></span
	></Hint>
{/snippet}

{#snippet menuLink(l: NavLink)}
	<DropdownMenu.Item>
		{#snippet child({ props })}
			<a href={l.href} {...props} class={[props.class, menuItem]} aria-current={l.current ? 'page' : undefined}
				data-sveltekit-reload={l.external || undefined}
				>{l.label}{#if l.count}{@render badge(l.count)}{/if}</a
			>
		{/snippet}
	</DropdownMenu.Item>
{/snippet}

{#snippet drawerLinkTo(l: NavLink)}
	<li>
		<a href={l.href} class={drawerLink} aria-current={l.current ? 'page' : undefined}
			data-sveltekit-reload={l.external || undefined}
			>{l.label}{#if l.count}{@render badge(l.count)}{/if}</a
		>
	</li>
{/snippet}

<header
	class="site-header sticky top-0 z-20 flex items-center gap-x-(--space-4) gap-y-(--space-2) border-b border-(--border) bg-(--surface) px-(--space-5) py-(--space-3) max-sm:gap-x-(--space-2) max-sm:px-(--space-3)"
>
	<a class="site-brand flex min-w-0 items-center gap-2 font-semibold text-(--text) no-underline" href="/">
		{#if brand.info?.logo_url}<img
				src={brand.info.logo_url}
				alt=""
				height="28"
				class="h-7 w-auto max-w-40 shrink-0 object-contain"
			/>{/if}
		<span class="truncate">{brand.info?.site_name ?? (session.info?.group_name || 'Enc0re')}</span>
	</a>

	<nav class="site-nav hidden min-w-0 flex-1 items-center gap-1 lg:flex" aria-label="Main">
		{#each items as item (item.label)}
			{#if item.kind === 'link'}
				<a href={item.href} class={topItem} aria-current={item.current ? 'page' : undefined}
					data-sveltekit-reload={item.external || undefined}
					>{item.label}{#if item.count}{@render badge(item.count)}{/if}</a
				>
			{:else}
				{@const count = groupCount(item)}
				<DropdownMenu.Root>
					<DropdownMenu.Trigger class={topItem} data-current={groupCurrent(item) ? '' : undefined}>
						{item.label}{#if count}{@render badge(count)}{/if}
						<ChevronDown class="size-4 opacity-70" aria-hidden="true" />
					</DropdownMenu.Trigger>
					<DropdownMenu.Content class="site-nav-menu w-auto min-w-44">
						{#each item.links as l (l.href)}{@render menuLink(l)}{/each}
						{#if item.sub}
							<DropdownMenu.Separator />
							<DropdownMenu.Sub>
								<DropdownMenu.SubTrigger
									class={item.sub.links.some((l) => l.current) ? 'font-semibold' : ''}
									>{item.sub.label}</DropdownMenu.SubTrigger
								>
								<DropdownMenu.SubContent class="site-nav-menu min-w-44">
									{#each item.sub.links as l (l.href)}{@render menuLink(l)}{/each}
								</DropdownMenu.SubContent>
							</DropdownMenu.Sub>
						{/if}
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			{/if}
		{/each}
	</nav>

	<div class="ms-auto flex shrink-0 items-center gap-1">
		<!-- Phones get a link to the search page; the box needs the room. -->
		<div class="me-1 hidden sm:block"><TitleSearch /></div>
		<a href="/search" class={['site-search-link sm:hidden', iconButton]}
			aria-current={page.url.pathname === '/search' ? 'page' : undefined}
			><SearchIcon aria-hidden="true" /><span class="visually-hidden">Search titles</span></a
		>
		<a href="/inbox" class={['site-inbox relative aria-[current=page]:bg-(--row)', iconButton]}
			aria-current={page.url.pathname === '/inbox' ? 'page' : undefined}
			aria-label={inboxLabel} title={inboxLabel}>
			<Inbox aria-hidden="true" />
			{#if inboxTotal}
				<span aria-hidden="true" class="absolute end-0 top-0 min-w-4 rounded-full bg-(--accent) px-0.5 text-center text-[0.65rem] leading-4 font-semibold text-(--accent-text)">{inboxTotal > 99 ? '99+' : inboxTotal}</span>
			{/if}
		</a>
		<Tooltip.Provider delayDuration={300}>
			<Tooltip.Root>
				<Tooltip.Trigger>
					{#snippet child({ props })}
						<button {...props} class={['site-scheme', iconButton]} onclick={switchScheme}>
							{#if rendered() === 'dark'}<Sun aria-hidden="true" />{:else}<Moon aria-hidden="true" />{/if}
							<span class="visually-hidden">{schemeLabel}</span>
						</button>
					{/snippet}
				</Tooltip.Trigger>
				<Tooltip.Content>{schemeLabel}</Tooltip.Content>
			</Tooltip.Root>
		</Tooltip.Provider>
		{#if session.info?.user}
			<AccountMenu
				username={session.info.user.username}
				avatarUrl={session.info.user.avatar_url}
				current={page.url.pathname === '/account'}
				{onsignout}
			/>
		{/if}
		<Sheet.Root bind:open={drawerOpen}>
			<Sheet.Trigger class={['site-menu-button lg:hidden', iconButton]}>
				<Menu aria-hidden="true" />
				<span class="visually-hidden">Menu</span>
			</Sheet.Trigger>
			<Sheet.Content side="right" class="site-drawer w-72 max-w-[85vw] gap-0 overflow-y-auto p-4">
				<Sheet.Title class="mb-3 pe-10">Menu</Sheet.Title>
				<nav aria-label="Main" class="flex flex-col gap-4">
					{#each items as item (item.label)}
						{#if item.kind === 'link'}
							<ul class="m-0 list-none p-0">{@render drawerLinkTo(item)}</ul>
						{:else}
							<section aria-label={item.label}>
								<h2 class="m-0 mb-1 px-3 text-xs font-semibold tracking-wide text-(--subtle) uppercase">
									{item.label}
								</h2>
								<ul class="m-0 list-none p-0">
									{#each item.links as l (l.href)}{@render drawerLinkTo(l)}{/each}
								</ul>
								{#if item.sub}
									<h3 class="m-0 mt-2 mb-1 px-3 text-xs font-semibold text-(--subtle)">{item.sub.label}</h3>
									<ul class="m-0 list-none p-0 ps-3">
										{#each item.sub.links as l (l.href)}{@render drawerLinkTo(l)}{/each}
									</ul>
								{/if}
							</section>
						{/if}
					{/each}
				</nav>
			</Sheet.Content>
		</Sheet.Root>
	</div>
</header>
