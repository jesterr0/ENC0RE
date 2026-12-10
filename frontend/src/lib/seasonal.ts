import type { Seasonal } from './api.ts';

/** Whether it snows today: "snow" always, "auto" from December 1 to January 1 (local date). */
export function snowing(setting: Seasonal, today: Date): boolean {
	if (setting === 'snow') return true;
	if (setting !== 'auto') return false;
	return today.getMonth() === 11 || (today.getMonth() === 0 && today.getDate() === 1);
}
