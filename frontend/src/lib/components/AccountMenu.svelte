<script lang="ts">
	// The header's account menu: avatar and name open Account and Sign out.
	// Stable hooks for custom CSS: .site-account (the button), .site-account-menu (the list).
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';
	import Avatar from '#lib/Avatar.svelte';
	import { brand } from '#lib/branding.svelte.ts';
	import BookOpen from '@lucide/svelte/icons/book-open';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import LogOut from '@lucide/svelte/icons/log-out';
	import UserRound from '@lucide/svelte/icons/user-round';

	let {
		username,
		avatarUrl,
		current = false,
		onsignout
	}: {
		username: string;
		avatarUrl: string | null;
		current?: boolean;
		onsignout: () => void;
	} = $props();
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger
		class="site-account inline-flex items-center gap-2 rounded-lg border border-transparent py-1 ps-1 pe-2 max-[30rem]:size-9 max-[30rem]:justify-center max-[30rem]:p-0 text-(--muted) outline-none hover:border-(--border) hover:text-(--text) focus-visible:ring-3 focus-visible:ring-ring/50 data-[state=open]:border-(--border) data-[state=open]:text-(--text)"
		aria-label={`Account menu for ${username}`}
	>
		<Avatar url={avatarUrl} name={username} size={26} />
		<span class={['max-w-40 truncate max-[30rem]:hidden', current && 'text-(--text)']}>{username}</span>
		<ChevronDown class="size-4 opacity-70 max-[30rem]:hidden" aria-hidden="true" />
	</DropdownMenu.Trigger>
	<DropdownMenu.Content align="end" class="site-account-menu min-w-48 *:whitespace-nowrap">
		<DropdownMenu.Label class="text-(--muted)">Signed in as {username}</DropdownMenu.Label>
		<DropdownMenu.Item>
			{#snippet child({ props })}
				<a href="/account" {...props} class={[props.class, 'no-underline text-inherit']}>
					<UserRound aria-hidden="true" /> Account and appearance
				</a>
			{/snippet}
		</DropdownMenu.Item>
		{#if brand.info?.docs_url}
			<!-- The guide is its own site (ENC0RE_DOCS_PATH), not a page of the app. -->
			<DropdownMenu.Item>
				{#snippet child({ props })}
					<a href={brand.info?.docs_url} target="_blank" rel="noopener" data-sveltekit-reload {...props}
						class={[props.class, 'no-underline text-inherit']}>
						<BookOpen aria-hidden="true" /> User Guide &amp; Docs
					</a>
				{/snippet}
			</DropdownMenu.Item>
		{/if}
		<DropdownMenu.Separator />
		<DropdownMenu.Item onSelect={onsignout}>
			<LogOut aria-hidden="true" /> Sign out
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>
