// Avatars for usernames shown anywhere (claim owners, history, releases).
// Lists carry bare usernames, so the map of every member's avatar is fetched
// once per signed-in member and shared. The member's own avatar comes from the
// session, so a new upload shows at once.
import { api } from './api.ts';
import { session } from './session.svelte.ts';

const cache = $state<{ forUser: number | null; map: Record<string, string> }>({ forUser: null, map: {} });
let pendingFor: number | null = null;

function ensureLoaded(userId: number) {
	if (cache.forUser === userId || pendingFor === userId) return;
	pendingFor = userId;
	// Written after the await, never while a template is reading.
	api
		.avatars()
		.then((map) => {
			cache.map = map;
			cache.forUser = userId;
		})
		.catch(() => {
			// No avatars is fine: initials show instead. Try again on the next read.
		})
		.finally(() => {
			if (pendingFor === userId) pendingFor = null;
		});
}

export function avatarFor(username: string): string | null {
	const me = session.info?.user;
	if (!me) return null;
	if (me.username === username) return me.avatar_url;
	ensureLoaded(me.id);
	return cache.map[username] ?? null;
}
