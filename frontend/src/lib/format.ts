// Date and time display shared by the manager pages.

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
	['year', 365 * 24 * 3600],
	['month', 30 * 24 * 3600],
	['week', 7 * 24 * 3600],
	['day', 24 * 3600],
	['hour', 3600],
	['minute', 60],
	['second', 1]
];

/** "3 hours ago", "in 2 minutes". */
export function ago(iso: string | null, now = Date.now()): string {
	if (!iso) return 'never';
	const seconds = (new Date(iso).getTime() - now) / 1000;
	for (const [unit, size] of UNITS) {
		if (Math.abs(seconds) >= size || unit === 'second') {
			return relative.format(Math.round(seconds / size), unit);
		}
	}
	return '';
}

/** Full local date and time, for tooltips and detail lines. */
export function dateTime(iso: string | null): string {
	return iso ? new Date(iso).toLocaleString() : '—';
}
