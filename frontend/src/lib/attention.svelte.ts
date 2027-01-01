import { api, type Attention } from './api.ts';
import { poll } from './poll.ts';

/** What needs staff's attention: the header's counts, its notice and the Review tab's count. */
export const attention = $state<{ info: Attention | null }>({ info: null });

let latest = 0;

/** Also call this after an action that changes a count in this tab. */
export async function refreshAttention() {
	const mine = ++latest;
	try {
		const info = await api.attention();
		if (mine === latest) attention.info = info;
	} catch {
		// Keep the last answer; the next check tries again.
	}
}

/** Check now and every minute. Returns the cleanup, for an $effect. */
export function watchAttention(): () => void {
	void refreshAttention();
	const stop = poll(refreshAttention, 60_000);
	return () => {
		stop();
		latest++;
		attention.info = null;
	};
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** The count on Review links: red while a member waits for a decision. */
export function reviewCount() {
	const { completion_requests: requests = 0, sightings = 0 } = attention.info ?? {};
	if (!requests && !sightings) return undefined;
	const text = [
		...(requests ? [plural(requests, 'claim completion request')] : []),
		...(sightings ? [`${plural(sightings, 'sighting')} to review`] : [])
	].join(', ');
	return { n: requests + sightings, important: requests, title: text, sr: text };
}

/** The count on Overview: sources and consumers that aren't working. */
export function problemCount() {
	const n = attention.info?.problems.length ?? 0;
	if (!n) return undefined;
	const text = plural(n, 'source problem');
	return { n, important: n, title: text, sr: text };
}
