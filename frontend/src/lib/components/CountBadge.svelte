<script lang="ts" module>
	/** A count badge: n, how many of those are important, its tooltip and its screen-reader text. */
	export type Count = { n: number; important: number; title: string; sr: string };
</script>

<script lang="ts">
	import Hint from '#lib/components/Hint.svelte';

	let { count }: { count: Count } = $props();
</script>

<Hint text={count.title}><span
	class={[
		'nav-count inline-block min-w-[1.3em] rounded-full px-[0.35em] text-center text-xs leading-normal font-semibold',
		count.important ? 'important bg-(--danger) text-(--bg) **:text-(--bg)!' : 'bg-(--row) text-(--text) ring-1 ring-(--border) ring-inset'
	]}
	><span aria-hidden="true">{count.n}</span><span class="visually-hidden">, {count.sr}</span></span
></Hint>
