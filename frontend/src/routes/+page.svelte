<script lang="ts">
	// The landing page after sign-in: News, the member's status, open requests, recent
	// activity and a few suggestions. Each section hides itself when its module is off,
	// its page is hidden from members, or it has nothing to show.
	import ForumNews from '#lib/ForumNews.svelte';
	import HomeActivity from '#lib/components/home/HomeActivity.svelte';
	import HomeStatus from '#lib/components/home/HomeStatus.svelte';
	import HomeSuggestions from '#lib/components/home/HomeSuggestions.svelte';
	import RequestStrip from '#lib/RequestStrip.svelte';
	import { session } from '#lib/session.svelte.ts';
</script>

{#if session.info?.user}
	<main class="home">
		<h1 class="visually-hidden">Home</h1>
		<ForumNews />
		<div class="home-columns grid items-start gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
			<div class="grid min-w-0 content-start gap-4">
				<HomeStatus />
				<RequestStrip />
			</div>
			<div class="grid min-w-0 content-start gap-4">
				<HomeActivity />
			</div>
		</div>
		<div class="suggestions-row"><HomeSuggestions /></div>
	</main>
{/if}

<style>
	@layer components {
		/* Matches the gap-4 between the columns above. Tailwind only scans lib/components,
		   so a utility class here (mt-4) would generate no CSS. */
		.suggestions-row {
			margin-block-start: 1rem;
		}
	}
</style>
