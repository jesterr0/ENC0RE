// How a release is worded wherever members see one: columns on the title page,
// one line everywhere else.
import type { ReleaseDetails } from './api.ts';

/** "2160p · DV HDR10 · x265 · DDP 7.1 · UHD BluRay · REPACK". What the name
 * doesn't say is left out; the variant's label stands in when nothing is known. */
export function releaseLine(r: { details: ReleaseDetails; variant_label: string }): string {
	const d = r.details;
	const parts = [d.resolution, d.dynamic_range, d.video, d.audio, d.source, d.cut, d.version];
	return parts.filter(Boolean).join(' · ') || r.variant_label;
}

/** "S01", "Specials", or null for a movie. */
export const seasonShort = (n: number | null) =>
	n === null ? null : n === 0 ? 'Specials' : `S${String(n).padStart(2, '0')}`;

function rangeRank(range: string | null): number {
	const r = range?.toLowerCase() ?? '';
	const dv = /\bdv\b|dolby/.test(r) ? 8 : 0;
	const hdr = /hdr10\+/.test(r) ? 4 : /hdr/.test(r) ? 2 : /hlg/.test(r) ? 1 : 0;
	return dv + hdr;
}

/** Season by season (specials last), and best quality first within one. */
export function bestFirst<T extends { season_number: number | null; details: ReleaseDetails; first_seen_at: string }>(
	releases: T[]
): T[] {
	const season = (n: number | null) => (n === null ? -1 : n === 0 ? Infinity : n);
	const height = (r: T) => parseInt(r.details.resolution ?? '', 10) || 0;
	const compare = (a: number, b: number) => (a === b ? 0 : a < b ? -1 : 1);
	return [...releases].sort(
		(a, b) =>
			compare(season(a.season_number), season(b.season_number)) ||
			compare(height(b), height(a)) ||
			compare(rangeRank(b.details.dynamic_range), rangeRank(a.details.dynamic_range)) ||
			a.first_seen_at.localeCompare(b.first_seen_at)
	);
}
