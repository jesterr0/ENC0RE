// Date and time display shared across the app.

import type { DateFormat } from './api.ts';
import { session } from './session.svelte.ts';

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

/** 20480 -> "20 KB". */
export function fileSize(bytes: number): string {
	if (bytes < 1024) return `${bytes} B`;
	const kb = bytes / 1024;
	return kb < 1024 ? `${Math.round(kb)} KB` : `${(kb / 1024).toFixed(kb < 10240 ? 1 : 0)} MB`;
}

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
export function dateTime(
	iso: string | null,
	zone = session.info?.appearance?.time_zone,
	format = session.info?.appearance?.date_format
): string {
	if (!iso) return '—';
	const date = new Date(iso);
	const timeZone = supportedTimeZone(zone);
	if (!format || Number.isNaN(date.getTime())) return date.toLocaleString(undefined, { timeZone });
	return `${numericDate(date, format, timeZone)} ${date.toLocaleTimeString(undefined, { timeZone })}`;
}

/** The calendar day of a timestamp in the member's time zone. */
export function timestampDate(iso: string): string {
	const date = new Date(iso);
	const timeZone = supportedTimeZone(session.info?.appearance?.time_zone);
	const format = session.info?.appearance?.date_format;
	return format && !Number.isNaN(date.getTime())
		? numericDate(date, format, timeZone)
		: date.toLocaleDateString(undefined, { timeZone });
}

/** A date without a time, displayed on the original calendar day. */
export function calendarDate(iso: string, options?: Intl.DateTimeFormatOptions): string {
	const date = new Date(iso + 'T00:00:00Z');
	const format = session.info?.appearance?.date_format;
	// Keep abbreviated labels, such as a chart month, at their requested precision.
	if (format && (!options || options.dateStyle) && !Number.isNaN(date.getTime())) {
		return numericDate(date, format, 'UTC');
	}
	return date.toLocaleDateString(undefined, { ...options, timeZone: 'UTC' });
}

function numericDate(date: Date, format: DateFormat, timeZone: string | undefined): string {
	const parts = new Intl.DateTimeFormat('en-US', {
		calendar: 'gregory',
		numberingSystem: 'latn',
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		timeZone
	}).formatToParts(date);
	const year = parts.find((part) => part.type === 'year')?.value.padStart(4, '0');
	const month = parts.find((part) => part.type === 'month')?.value;
	const day = parts.find((part) => part.type === 'day')?.value;
	if (format === 'ymd') return `${year}-${month}-${day}`;
	if (format === 'dmy') return `${day}/${month}/${year}`;
	return `${month}/${day}/${year}`;
}

const timeZones = new Map<string, string | undefined>();

function supportedTimeZone(timeZone: string | null | undefined): string | undefined {
	if (!timeZone) return undefined;
	if (!timeZones.has(timeZone)) {
		try {
			new Intl.DateTimeFormat(undefined, { timeZone });
			timeZones.set(timeZone, timeZone);
		} catch (error) {
			// A device can have older time zone data than the one that saved this preference.
			if (!(error instanceof RangeError)) throw error;
			timeZones.set(timeZone, undefined);
		}
	}
	return timeZones.get(timeZone);
}
