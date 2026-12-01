import { api, setCsrfToken, type SessionInfo } from './api.ts';

// App-wide session state. Loaded once by the root layout; updated on login,
// setup, and logout.
export const session = $state<{ loaded: boolean; info: SessionInfo | null }>({
	loaded: false,
	info: null
});

export function applySession(info: SessionInfo) {
	session.info = info;
	session.loaded = true;
	setCsrfToken(info.csrf_token);
}

export async function loadSession() {
	applySession(await api.session());
}
