<script lang="ts">
	// The header's title search: a combobox (ARIA 1.2 pattern) that suggests
	// titles as you type. Arrow keys move through the suggestions, Enter opens
	// one, or the full results on /search when none is picked. "/" anywhere
	// outside a text field focuses it.
	// Stable hooks for custom CSS (docs/operating/theming.md): .site-search, .site-search-list.
	import Search from '@lucide/svelte/icons/search';
	import { goto } from '$app/navigation';
	import { api, type SearchHit } from '#lib/api.ts';
	import { posterUrl } from '#lib/tmdb.ts';

	const LIMIT = 8;
	const DEBOUNCE_MS = 200;
	// Shorter text matches whole titles only ("It", "Up"), which still helps.
	const MIN_CHARS = 2;

	const id = $props.id();
	const listId = `${id}-list`;

	let input: HTMLInputElement;
	let q = $state('');
	let hits = $state<SearchHit[]>([]);
	let open = $state(false);
	let loading = $state(false);
	let failed = $state(false);
	// -1: nothing picked; hits.length: the "all results" row.
	let active = $state(-1);
	let timer: ReturnType<typeof setTimeout> | undefined;
	let inflight: AbortController | undefined;

	const trimmed = $derived(q.trim());
	const optionId = (i: number) => `${id}-opt-${i}`;
	const year = (h: SearchHit) => h.release_date?.slice(0, 4) ?? '';
	const href = (h: SearchHit) => `/title/${h.media_type}/${h.tmdb_id}`;

	function stateText(h: SearchHit): string {
		if (h.blocked) return 'blocked';
		const parts = [];
		if (h.active_claims) parts.push(`${h.active_claims} claimed`);
		if (h.releases) parts.push(`${h.releases} released`);
		return parts.join(' · ');
	}

	function oninput() {
		clearTimeout(timer);
		inflight?.abort();
		active = -1;
		if (trimmed.length < MIN_CHARS) {
			hits = [];
			open = false;
			loading = false;
			return;
		}
		loading = true;
		timer = setTimeout(fetchHits, DEBOUNCE_MS);
	}

	async function fetchHits() {
		const controller = new AbortController();
		inflight = controller;
		try {
			const found = await api.search(trimmed, LIMIT, controller.signal);
			if (controller.signal.aborted) return;
			hits = found;
			failed = false;
			open = document.activeElement === input;
		} catch (e) {
			if ((e as Error).name === 'AbortError') return;
			hits = [];
			failed = true;
			open = document.activeElement === input;
		} finally {
			if (inflight === controller) loading = false;
		}
	}

	function close() {
		open = false;
		active = -1;
	}

	function go(i: number) {
		const target = i >= 0 && i < hits.length ? href(hits[i]) : `/search?q=${encodeURIComponent(trimmed)}`;
		close();
		input.blur();
		if (i >= 0 && i < hits.length) q = '';
		goto(target);
	}

	function onkeydown(e: KeyboardEvent) {
		const count = hits.length + 1; // the suggestions plus "all results"
		switch (e.key) {
			case 'ArrowDown':
				if (!trimmed) return;
				e.preventDefault();
				if (!open) open = true;
				else active = (active + 1) % count;
				break;
			case 'ArrowUp':
				if (!open) return;
				e.preventDefault();
				active = active <= 0 ? count - 1 : active - 1;
				break;
			case 'Enter':
				if (!trimmed) return;
				e.preventDefault();
				go(open ? active : -1);
				break;
			case 'Escape':
				if (open) {
					e.preventDefault();
					close();
				} else if (q) {
					e.preventDefault();
					q = '';
					oninput();
				}
				break;
			case 'Tab':
				close();
				break;
		}
	}

	// "/" focuses the search unless the member is typing somewhere.
	function onWindowKey(e: KeyboardEvent) {
		if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
		const t = e.target as HTMLElement | null;
		if (t?.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]')) return;
		e.preventDefault();
		input.focus();
		input.select();
	}

	$effect(() => {
		if (active >= 0) document.getElementById(optionId(active))?.scrollIntoView({ block: 'nearest' });
	});

	const announce = $derived(
		!open || loading
			? ''
			: failed
				? 'Search failed.'
				: hits.length
					? `${hits.length} suggestion${hits.length === 1 ? '' : 's'}. Use the arrow keys to pick one.`
					: 'No titles found.'
	);
</script>

<svelte:window onkeydown={onWindowKey} />

<div class="site-search" role="search">
	<label for={id} class="visually-hidden">Search titles</label>
	<Search class="icon" aria-hidden="true" />
	<input
		bind:this={input}
		bind:value={q}
		{id}
		type="search"
		role="combobox"
		autocomplete="off"
		spellcheck="false"
		placeholder="Search titles…"
		enterkeyhint="search"
		aria-autocomplete="list"
		aria-expanded={open}
		aria-controls={listId}
		aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
		aria-keyshortcuts="/"
		{oninput}
		{onkeydown}
		onfocus={() => {
			if (trimmed.length >= MIN_CHARS && (hits.length || failed)) open = true;
		}}
		onblur={close}
	/>
	{#if !q}<kbd class="hint" aria-hidden="true">/</kbd>{/if}
	<!-- Options take no focus: mousedown is cancelled so the input keeps it. -->
	<ul id={listId} class="site-search-list" role="listbox" aria-label="Title suggestions" hidden={!open}>
		{#each hits as h, i (`${h.media_type}/${h.tmdb_id}`)}
			{@const extra = stateText(h)}
			<!-- Keys are handled on the combobox input (aria-activedescendant). -->
			<!-- svelte-ignore a11y_click_events_have_key_events -->
			<li
				id={optionId(i)}
				role="option"
				aria-selected={active === i}
				onmousedown={(e) => e.preventDefault()}
				onclick={() => go(i)}
				onmousemove={() => (active = i)}
			>
				{#if h.poster_path}
					<img src={posterUrl(h.poster_path, 92)} alt="" width="32" height="48" loading="lazy"
						referrerpolicy="no-referrer" />
				{:else}
					<span class="no-poster" aria-hidden="true"></span>
				{/if}
				<span class="text">
					<span class="name">{h.title ?? `TMDB ${h.tmdb_id}`}{#if year(h)}{' '}<span class="year">({year(h)})</span>{/if}</span>
					<span class="meta">
						{h.media_type === 'movie' ? 'Movie' : 'Series'}{#if h.original_title && h.original_title !== h.title}
							· <span lang="">{h.original_title}</span>{/if}{#if extra} · <span class={h.blocked ? 'blocked' : ''}>{extra}</span>{/if}
					</span>
				</span>
			</li>
		{/each}
		{#if failed}
			<li class="note" role="presentation">Search failed. Press Enter to try the results page.</li>
		{:else if !hits.length}
			<li class="note" role="presentation">No titles found.</li>
		{/if}
		<!-- svelte-ignore a11y_click_events_have_key_events -->
		<li
			id={optionId(hits.length)}
			role="option"
			class="all"
			aria-selected={active === hits.length}
			onmousedown={(e) => e.preventDefault()}
			onclick={() => go(hits.length)}
			onmousemove={() => (active = hits.length)}
		>
			All results for “{trimmed}”
		</li>
	</ul>
	<span class="visually-hidden" role="status">{announce}</span>
</div>

<style>
	@layer components {
		.site-search {
			position: relative;
			display: flex;
			align-items: center;
			inline-size: clamp(10rem, 22vw, 18rem);
		}
		.site-search :global(.icon) {
			position: absolute;
			inset-inline-start: 0.6rem;
			inline-size: 1rem;
			block-size: 1rem;
			color: var(--subtle);
			pointer-events: none;
		}
		input {
			inline-size: 100%;
			padding: 0.35rem 1.8rem 0.35rem 2rem;
			border: 1px solid var(--border);
			border-radius: 999px;
			background: var(--bg);
			color: var(--text);
			font: inherit;
			font-size: var(--text-sm);
		}
		input::-webkit-search-cancel-button {
			cursor: pointer;
		}
		.hint {
			position: absolute;
			inset-inline-end: 0.6rem;
			padding: 0 0.35rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-sm);
			color: var(--subtle);
			font-size: var(--text-xs);
			pointer-events: none;
		}
		.site-search-list {
			position: absolute;
			inset-block-start: calc(100% + 0.35rem);
			inset-inline-end: 0;
			z-index: 30;
			inline-size: min(26rem, calc(100vw - 2rem));
			max-block-size: min(32rem, 70vh);
			overflow-y: auto;
			margin: 0;
			padding: 0.25rem;
			list-style: none;
			border: 1px solid var(--border);
			border-radius: var(--radius-md, 0.5rem);
			background: var(--surface);
			box-shadow: 0 8px 24px rgb(0 0 0 / 0.25);
		}
		.site-search-list[hidden] {
			display: none;
		}
		[role='option'] {
			display: flex;
			align-items: center;
			gap: 0.6rem;
			padding: 0.3rem 0.45rem;
			border-radius: var(--radius-sm);
			cursor: pointer;
		}
		[role='option'][aria-selected='true'] {
			background: var(--row);
			box-shadow: inset 2px 0 0 var(--accent);
		}
		img,
		.no-poster {
			flex: none;
			inline-size: 2rem;
			block-size: 3rem;
			object-fit: cover;
			border-radius: 3px;
			background: var(--row);
		}
		.text {
			display: grid;
			min-inline-size: 0;
		}
		.name,
		.meta {
			overflow: hidden;
			text-overflow: ellipsis;
			white-space: nowrap;
		}
		.name {
			font-weight: 600;
		}
		.year {
			font-weight: 400;
			color: var(--muted);
		}
		.meta {
			font-size: var(--text-xs);
			color: var(--muted);
		}
		.blocked {
			color: var(--danger);
		}
		.note {
			padding: 0.5rem;
			color: var(--muted);
			font-size: var(--text-sm);
		}
		.all {
			justify-content: center;
			margin-block-start: 0.15rem;
			border-block-start: 1px solid var(--border);
			border-radius: 0;
			font-size: var(--text-sm);
			color: var(--accent);
		}
	}
</style>
