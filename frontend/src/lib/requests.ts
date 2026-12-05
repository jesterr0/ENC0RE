// Tracker requests (docs/scope/request-sources.md): display helpers.
import type { RequestedInfo, TrackerRequest } from './api.ts';

/** "125,000 BON"; null when the request has no reward. */
export function reward(amount: string | number | null, unit: string | null): string | null {
	if (amount === null || amount === undefined || !unit) return null;
	const n = Number(amount);
	if (!Number.isFinite(n) || n === 0) return null;
	return `${n.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${unit}`;
}

/** The tooltip of a Requested badge: source, how many, and the best reward. */
export function requestedTitle(r: RequestedInfo): string {
	const bounty = reward(r.reward_amount, r.reward_unit);
	const many = r.count > 1 ? `${r.count} open requests, best on ${r.source}` : `Requested on ${r.source}`;
	return bounty ? `${many}: ${bounty}` : many;
}

/** What a request asks for, as a short phrase: "Season 2 · 2160p", "Movie", "Season 1 episode 5". */
export function askText(r: TrackerRequest): string {
	if (!r.media_type) return 'no title yet';
	const scope =
		r.media_type === 'movie'
			? null
			: r.season_number === 0
				? 'Specials'
				: `Season ${r.season_number}`;
	const episode = r.episode_number !== null && r.episode_number !== undefined ? `episode ${r.episode_number}` : null;
	return [[scope, episode].filter(Boolean).join(' '), r.variant_label ?? 'any variant']
		.filter(Boolean)
		.join(' · ');
}

export const STATE_NAME = { open: 'Open', pending: 'Pending', filled: 'Filled' } as const;
