<script lang="ts">
	// Light and dark colour pickers for every palette token, with contrast warnings.
	// Tokens left unset keep the built-in colours (lib/palette.ts).
	import type { Palette, PaletteToken } from './api.ts';
	import {
		buttonsFollowAccent,
		contrastWarnings,
		EDITABLE,
		effective,
		fullHex,
		LABELS,
		type Scheme
	} from './palette.ts';

	let { palette = $bindable(), onchange }: { palette: Palette; onchange?: () => void } = $props();

	const warnings = $derived(contrastWarnings(palette));

	function setColor(scheme: Scheme, token: PaletteToken, value: string) {
		// An older palette's buttons follow its accent. Editing one button colour
		// keeps the other where it was, instead of jumping back to the built-in one.
		if ((token === 'button' || token === 'button-text') && buttonsFollowAccent(palette[scheme])) {
			palette[scheme].button = effective(palette, scheme, 'button');
			palette[scheme]['button-text'] = effective(palette, scheme, 'button-text');
		}
		palette[scheme][token] = value;
		onchange?.();
	}

	function resetColor(scheme: Scheme, token: PaletteToken) {
		delete palette[scheme][token];
		onchange?.();
	}
</script>

<fieldset>
	<legend>Colours</legend>
	<p class="muted">Changes preview immediately. Reset returns a colour to the built-in one.</p>
	<div class="palette" role="table" aria-label="Palette">
		<div role="row" class="head">
			<span role="columnheader">Token</span><span role="columnheader">Light</span><span role="columnheader">Dark</span>
		</div>
		{#each EDITABLE as token (token)}
			<div role="row">
				<span role="rowheader">{LABELS[token]}</span>
				{#each ['light', 'dark'] as const as scheme (scheme)}
					<span role="cell" class="swatch">
						<input type="color" value={fullHex(effective(palette, scheme, token))}
							aria-label={`${LABELS[token]}, ${scheme} scheme`}
							oninput={(e) => setColor(scheme, token, e.currentTarget.value)} />
						{#if palette[scheme][token]}
							<button type="button" class="link" onclick={() => resetColor(scheme, token)}
								aria-label={`Reset ${LABELS[token]}, ${scheme} scheme`}>Reset</button>
						{/if}
					</span>
				{/each}
			</div>
		{/each}
	</div>
</fieldset>

{#if warnings.length}
	<div class="warning" role="status">
		<p><strong>Low contrast</strong> (text needs at least 4.5:1):</p>
		<ul>
			{#each warnings as w (`${w.scheme}${w.fg}${w.bg}`)}
				<li>{w.scheme}: {LABELS[w.fg]} on {LABELS[w.bg]} is {w.value.toFixed(2)}:1</li>
			{/each}
		</ul>
	</div>
{/if}

<style>
	@layer components {
		fieldset {
			border: 1px solid var(--border);
			border-radius: var(--radius-sm);
			padding: var(--space-3) var(--space-4);
		}
		.palette {
			display: grid;
			gap: 0.3rem;
		}
		.palette [role='row'] {
			display: grid;
			grid-template-columns: minmax(10rem, 1fr) 8rem 8rem;
			align-items: center;
			gap: var(--space-3);
		}
		.palette .head {
			color: var(--muted);
			font-size: var(--text-sm);
		}
		.swatch {
			display: flex;
			align-items: center;
			gap: 0.4rem;
		}
		.swatch input[type='color'] {
			inline-size: 2.75rem;
			block-size: 2rem;
			padding: 0;
		}
		button.link {
			background: none;
			border: 0;
			padding: 0;
			color: var(--accent);
			text-decoration: underline;
			font-size: var(--text-sm);
		}
		.warning {
			border-left: 4px solid var(--danger);
			padding-left: var(--space-3);
		}
		.warning ul {
			margin: var(--space-1) 0 0;
		}
	}
</style>
