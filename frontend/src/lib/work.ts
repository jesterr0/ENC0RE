// Shared helpers for lists of claimable work (Browse, Suggestions): grouping a
// series' seasons, year labels, and state summaries.
import type { BrowseItem } from './api.ts';

// Open work gets no label: the group's catalogue is only what it has recorded, so
// "nothing recorded" can't be told apart from "nothing needed". Only facts show.
export const STATE_LABEL = { claimed: 'Claimed', released: 'Released' } as const;

export type WorkGroup = { key: string; items: BrowseItem[] };

export function year(date: string | null) {
	return date ? date.slice(0, 4) : '—';
}

/** A season's own air year; the series' first air year when it has none. */
export function itemYear(item: BrowseItem) {
	return year(item.air_date ?? item.release_date);
}

/**
 * Rows come sorted by series then season, so a series' seasons on one page are
 * adjacent: fold them into one group. Movies are always one item per group.
 */
export function groupWork(items: BrowseItem[], mediaType: 'movie' | 'tv'): WorkGroup[] {
	const out: WorkGroup[] = [];
	for (const item of items) {
		const last = out.at(-1);
		if (mediaType === 'tv' && last && last.items[0].tmdb_id === item.tmdb_id) last.items.push(item);
		else out.push({ key: `${item.tmdb_id}:${item.season_number}`, items: [item] });
	}
	return out;
}

export function yearRange(items: BrowseItem[]) {
	const years = items.map(itemYear).filter((y) => y !== '—').sort();
	if (!years.length) return '—';
	return years[0] === years.at(-1) ? years[0] : `${years[0]}–${years.at(-1)}`;
}

/** [state, count] for each recorded state present (claimed, released); open work isn't counted. */
export function summary(items: BrowseItem[]) {
	return (['claimed', 'released'] as const)
		.map((state) => [state, items.filter((i) => i.state === state).length] as const)
		.filter(([, n]) => n > 0);
}

export function itemName(item: BrowseItem) {
	const title = item.title ?? `TMDb ${item.tmdb_id}`;
	return item.season_number !== null ? `${title}, season ${item.season_number}` : title;
}

export function seasonLabel(item: BrowseItem) {
	if (item.season_number === 0) return 'Specials';
	return item.season_name && !/^season \d+$/i.test(item.season_name)
		? `S${item.season_number} · ${item.season_name}`
		: `Season ${item.season_number}`;
}
