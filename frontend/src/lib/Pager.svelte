<script lang="ts">
	// Page links for a paged list. `href(n)` builds page n's URL, so each page is
	// a real link (back button, open in a new tab).
	//   <Pager page={2} pages={5} href={(n) => `?page=${n}`} label="Topic pages" />
	let { page, pages, href, label = 'Pages' }: {
		page: number;
		pages: number;
		href: (n: number) => string;
		label?: string;
	} = $props();

	// First, last, and two either side of the current page; gaps become "…".
	const shown = $derived.by(() => {
		const wanted = new Set([1, pages, page - 2, page - 1, page, page + 1, page + 2]);
		const out: (number | null)[] = [];
		let last = 0;
		for (let n = 1; n <= pages; n++) {
			if (!wanted.has(n)) continue;
			if (n - last > 1) out.push(null);
			out.push(n);
			last = n;
		}
		return out;
	});
</script>

{#if pages > 1}
	<nav class="pager" aria-label={label}>
		{#if page > 1}<a href={href(page - 1)} rel="prev">Previous</a>{/if}
		{#each shown as n, i (n ?? `gap-${i}`)}
			{#if n === null}
				<span class="gap" aria-hidden="true">…</span>
			{:else if n === page}
				<a href={href(n)} aria-current="page">{n}</a>
			{:else}
				<a href={href(n)}>{n}</a>
			{/if}
		{/each}
		{#if page < pages}<a href={href(page + 1)} rel="next">Next</a>{/if}
	</nav>
{/if}

<style>
	@layer components {
		.pager {
			display: flex;
			flex-wrap: wrap;
			gap: 0.25rem;
			align-items: center;
		}
		.pager a {
			min-inline-size: 2rem;
			padding: 0.15rem 0.5rem;
			border: 1px solid var(--border);
			border-radius: var(--radius-md);
			text-align: center;
			text-decoration: none;
		}
		.pager a[aria-current='page'] {
			border-color: var(--accent);
			font-weight: 600;
		}
		.gap {
			color: var(--muted);
		}
	}
</style>
