/**
 * Run `check` every `everyMs` while the tab is visible, and at once when the tab
 * comes back into view or the window regains focus. Hidden tabs stay quiet.
 * Returns the cleanup, for an $effect.
 */
export function poll(check: () => void, everyMs: number): () => void {
	const tick = () => {
		if (!document.hidden) check();
	};
	const timer = window.setInterval(tick, everyMs);
	document.addEventListener('visibilitychange', tick);
	window.addEventListener('focus', tick);
	return () => {
		window.clearInterval(timer);
		document.removeEventListener('visibilitychange', tick);
		window.removeEventListener('focus', tick);
	};
}
