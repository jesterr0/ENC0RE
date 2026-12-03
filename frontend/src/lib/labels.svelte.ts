// Member labels for usernames shown anywhere (docs/scope/member-labels.md).
// Lists carry bare usernames, so the label definitions and the username → labels
// map are fetched once per signed-in member and shared, like avatars.svelte.ts.
// The server leaves out labels the member may not see.
import { api, type LabelsInfo, type MemberLabel } from './api.ts';
import { session } from './session.svelte.ts';

const cache = $state<{ forUser: number | null; info: LabelsInfo | null }>({ forUser: null, info: null });
let pendingFor: number | null = null;

function load(userId: number) {
	pendingFor = userId;
	// Written after the await, never while a template is reading.
	return api
		.labels()
		.then((info) => {
			cache.info = info;
			cache.forUser = userId;
		})
		.catch(() => {
			// No labels is fine: names show plain. Try again on the next read.
		})
		.finally(() => {
			if (pendingFor === userId) pendingFor = null;
		});
}

function current(): LabelsInfo | null {
	const me = session.info?.user;
	if (!me) return null;
	if (cache.forUser !== me.id && pendingFor !== me.id) load(me.id);
	return cache.forUser === me.id ? cache.info : null;
}

/** After a manager changes labels or assignments. */
export function reloadLabels(): Promise<void> {
	const me = session.info?.user;
	return me ? load(me.id) : Promise.resolve();
}

/** Every label the member may see, in display order. */
export function allLabels(): MemberLabel[] {
	return current()?.labels ?? [];
}

/** The member's labels, in display order. */
export function labelsFor(username: string): MemberLabel[] {
	const info = current();
	if (!info) return [];
	const ids = info.members[username];
	if (!ids) return [];
	const byId = new Map(info.labels.map((l) => [l.id, l]));
	return ids.map((id) => byId.get(id)).filter((l): l is MemberLabel => !!l);
}

/** Black or white, whichever contrasts more with the colour. */
export function chipText(color: string): string {
	const [r, g, b] = [1, 3, 5].map((i) => {
		const c = parseInt(color.slice(i, i + 2), 16) / 255;
		return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
	// Contrast with black (lum + 0.05) / 0.05 vs with white 1.05 / (lum + 0.05).
	return (lum + 0.05) / 0.05 >= 1.05 / (lum + 0.05) ? '#000000' : '#ffffff';
}
