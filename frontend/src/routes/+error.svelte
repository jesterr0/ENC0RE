<script lang="ts">
	import { page } from '$app/state';
</script>

<svelte:head>
	<title>{page.status} · {page.error?.message ?? 'Error'}</title>
</svelte:head>

<main>
	<h1>{page.status} {page.error?.message ?? 'Error'}</h1>
</main>
