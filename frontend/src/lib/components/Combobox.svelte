<script lang="ts">
	// A text field with suggestions (ARIA 1.2 combobox with a list popup). Typing
	// filters the options; with `oncreate`, text that matches none offers
	// `Add "text"`, which makes a new option and picks it. Empty text means "none".
	//   <Combobox value={key} {options} onchange={(v) => ...} oncreate={async (text) => key} />
	// Arrow keys move, Enter picks, Escape puts the picked label back.
	// Stable hooks for custom CSS: .app-combobox (the field), .app-combobox-list.
	import { tick } from 'svelte';
	import type { ComboOption } from './combobox.ts';

	let {
		id: inputId,
		value = '',
		disabled = false,
		options,
		onchange,
		oncreate,
		placeholder = '',
		noneLabel = 'None',
		'aria-label': ariaLabel
	}: {
		id?: string;
		value?: string;
		disabled?: boolean;
		options: ComboOption[];
		onchange?: (value: string) => void;
		/** Make an option from typed text; return its value, or throw with a message. */
		oncreate?: (text: string) => Promise<string>;
		placeholder?: string;
		noneLabel?: string;
		'aria-label'?: string;
	} = $props();

	const generatedId = $props.id();
	const id = $derived(inputId ?? generatedId);
	const listId = `${generatedId}-list`;
	const optionId = (i: number) => `${generatedId}-opt-${i}`;

	/** How text is compared: case, accents, apostrophes and punctuation ignored. */
	const fold = (s: string) =>
		s
			.normalize('NFKD')
			.replace(/\p{M}/gu, '')
			.toLowerCase()
			.replace(/['’]/g, '')
			.replace(/[^\p{L}\p{N}+]+/gu, ' ')
			.trim();

	let input: HTMLInputElement;
	let list: HTMLUListElement;
	let text = $state('');
	let editing = $state(false);
	/** The member has typed since the list opened: only then does text filter it. */
	let dirty = $state(false);
	let open = $state(false);
	let active = $state(-1);
	let busy = $state(false);
	let error = $state<string | null>(null);
	let box = $state({ left: 0, edge: 0, width: 0, height: 0, above: false });

	const selected = $derived(options.find((o) => o.value === value));
	const shown = $derived(editing ? text : (selected?.label ?? ''));
	const query = $derived(fold(text));

	type Row = { kind: 'none' } | { kind: 'option'; option: ComboOption } | { kind: 'add'; text: string };
	const rows = $derived.by<Row[]>(() => {
		const out: Row[] = [];
		const typed = dirty && query !== '';
		if (!typed) out.push({ kind: 'none' });
		for (const o of options) if (!typed || fold(o.label).includes(query)) out.push({ kind: 'option', option: o });
		if (typed && oncreate && !options.some((o) => fold(o.label) === query))
			out.push({ kind: 'add', text: text.trim() });
		return out;
	});

	function place() {
		const r = input.getBoundingClientRect();
		const viewport = window.visualViewport;
		const viewportTop = viewport?.offsetTop ?? 0;
		const viewportLeft = viewport?.offsetLeft ?? 0;
		const viewportWidth = viewport?.width ?? document.documentElement.clientWidth;
		const viewportHeight = viewport?.height ?? document.documentElement.clientHeight;
		const below = viewportTop + viewportHeight - r.bottom - 8;
		const above = r.top - viewportTop - 8;
		const openAbove = below < 144 && above > below;
		const width = Math.min(Math.max(r.width, 200), viewportWidth - 16);
		box = {
			left: Math.max(viewportLeft + 8, Math.min(r.left, viewportLeft + viewportWidth - width - 8)),
			edge: openAbove ? r.top - 4 : r.bottom + 4,
			width,
			height: Math.max(0, openAbove ? above : below),
			above: openAbove
		};
	}

	function show() {
		place();
		open = true;
	}

	function close(revert = true) {
		open = false;
		active = -1;
		if (revert) {
			editing = false;
			dirty = false;
			text = '';
			error = null;
		}
	}

	function pick(v: string) {
		close();
		if (v !== value) onchange?.(v);
	}

	async function choose(row: Row) {
		if (row.kind === 'none') return pick('');
		if (row.kind === 'option') return pick(row.option.value);
		if (!oncreate || busy) return;
		busy = true;
		error = null;
		try {
			const v = await oncreate(row.text);
			busy = false;
			pick(v);
		} catch (e) {
			busy = false;
			error = (e as Error).message;
			show();
		}
	}

	function oninput() {
		editing = true;
		dirty = true;
		error = null;
		active = -1;
		show();
	}

	function onfocus() {
		editing = true;
		text = selected?.label ?? '';
		show();
		tick().then(() => input?.select());
	}

	function onblur() {
		// Cleared text means none; anything else goes back to the picked label.
		const cleared = editing && text.trim() === '' && value !== '';
		close();
		if (cleared) onchange?.('');
	}

	function onkeydown(e: KeyboardEvent) {
		switch (e.key) {
			case 'ArrowDown':
				e.preventDefault();
				if (!open) show();
				else active = (active + 1) % rows.length;
				break;
			case 'ArrowUp':
				if (!open) return;
				e.preventDefault();
				active = active <= 0 ? rows.length - 1 : active - 1;
				break;
			case 'Enter': {
				if (!open) return;
				e.preventDefault();
				// With nothing picked, an exact match wins, else the add row.
				const exact = rows.find((r) => r.kind === 'option' && fold(r.option.label) === query);
				const row = rows[active] ?? exact ?? rows.find((r) => r.kind === 'add');
				if (row) choose(row);
				break;
			}
			case 'Escape':
				if (open) {
					e.preventDefault();
					close();
				}
				break;
			case 'Tab':
				// blur decides what the text means.
				break;
		}
	}

	$effect(() => {
		if (open && active >= 0) document.getElementById(optionId(active))?.scrollIntoView({ block: 'nearest' });
	});

	// The list sits in the top layer: a table wrapper would clip it, and a dialog's
	// transform would move a fixed-position one. Coordinates are the window's.
	$effect(() => {
		if (!list) return;
		const shownNow = list.matches(':popover-open');
		if (open && !shownNow) list.showPopover();
		else if (!open && shownNow) list.hidePopover();
	});

	// Follow the field while the page moves.
	$effect(() => {
		if (!open) return;
		const move = () => place();
		window.addEventListener('resize', move);
		window.addEventListener('scroll', move, true);
		const viewport = window.visualViewport;
		viewport?.addEventListener('resize', move);
		viewport?.addEventListener('scroll', move);
		return () => {
			window.removeEventListener('resize', move);
			window.removeEventListener('scroll', move, true);
			viewport?.removeEventListener('resize', move);
			viewport?.removeEventListener('scroll', move);
		};
	});

	const announce = $derived(
		!open ? '' : error ? error : `${rows.length} suggestion${rows.length === 1 ? '' : 's'}.`
	);
</script>

<div class="app-combobox">
	<input
		bind:this={input}
		{id}
		{disabled}
		type="text"
		role="combobox"
		autocomplete="off"
		spellcheck="false"
		{placeholder}
		aria-label={ariaLabel}
		aria-autocomplete="list"
		aria-expanded={open}
		aria-controls={listId}
		aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
		value={shown}
		oninput={(e) => {
			text = e.currentTarget.value;
			oninput();
		}}
		{onfocus}
		{onblur}
		{onkeydown}
		onclick={() => !open && show()}
	/>
	<!-- Options take no focus: mousedown is cancelled so the input keeps it. -->
	<ul
		bind:this={list}
		id={listId}
		class="app-combobox-list"
		role="listbox"
		aria-label={ariaLabel}
		popover="manual"
		style:left="{box.left}px"
		class:above={box.above}
		style:top="{box.edge}px"
		style:--available-height="{box.height}px"
		style:width="{box.width}px"
	>
		{#each rows as row, i (row.kind === 'option' ? `o:${row.option.value}` : row.kind)}
			<!-- Keys are handled on the combobox input (aria-activedescendant). -->
			<!-- svelte-ignore a11y_click_events_have_key_events -->
			<li
				id={optionId(i)}
				role="option"
				class:add={row.kind === 'add'}
				class:none={row.kind === 'none'}
				aria-selected={active === i}
				data-current={row.kind === 'option' ? row.option.value === value : row.kind === 'none' ? value === '' : undefined}
				onmousedown={(e) => e.preventDefault()}
				onclick={() => choose(row)}
				onmousemove={() => (active = i)}
			>
				{#if row.kind === 'none'}
					{noneLabel}
				{:else if row.kind === 'option'}
					{row.option.label}{#if row.option.note}<span class="note">{row.option.note}</span>{/if}
				{:else}
					{busy ? 'Adding…' : `Add “${row.text}”`}
				{/if}
			</li>
		{/each}
		{#if error}<li class="error" role="presentation">{error}</li>{/if}
		{#if !rows.length && !error}<li class="empty" role="presentation">No match.</li>{/if}
	</ul>
	<span class="visually-hidden" role="status">{announce}</span>
</div>

<style>
	@layer components {
		.app-combobox {
			position: relative;
			inline-size: 100%;
		}
		input {
			inline-size: 100%;
			min-inline-size: 7rem;
			padding: 0.4rem 0.6rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-sm);
			background: var(--input);
			color: var(--text);
			font: inherit;
			font-size: var(--text-sm);
		}
		.app-combobox-list {
			position: fixed;
			inset: auto;
			margin: 0;
			max-block-size: min(18rem, 50dvh, var(--available-height));
			overflow-y: auto;
			padding: 0.25rem;
			list-style: none;
			border: 1px solid var(--border);
			border-radius: var(--radius-md, 0.5rem);
			background: var(--surface);
			box-shadow: 0 8px 24px rgb(0 0 0 / 0.25);
		}
		.app-combobox-list.above {
			transform: translateY(-100%);
		}
		@media (width < 48rem) {
			input { font-size: var(--text-base); }
		}
		[role='option'] {
			padding: 0.3rem 0.45rem;
			border-radius: var(--radius-sm);
			font-size: var(--text-sm);
			cursor: pointer;
		}
		[role='option'][aria-selected='true'] {
			background: var(--row);
			box-shadow: inset 2px 0 0 var(--accent);
		}
		[role='option'][data-current='true'] {
			font-weight: 600;
		}
		.none {
			color: var(--muted);
		}
		.add {
			color: var(--accent);
		}
		.note {
			margin-inline-start: 0.4rem;
			color: var(--muted);
			font-size: var(--text-xs);
			font-weight: 400;
		}
		.error,
		.empty {
			padding: 0.4rem 0.45rem;
			font-size: var(--text-sm);
		}
		.error {
			color: var(--danger);
		}
		.empty {
			color: var(--muted);
		}
	}
</style>
