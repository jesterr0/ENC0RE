import { api, setCsrfToken, type Appearance, type SessionInfo } from './api.ts';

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

/** After the member uploads or removes their avatar. */
export function setAvatar(url: string | null) {
	if (session.info?.user) session.info.user.avatar_url = url;
}

/** After the member changes their theme, scheme, or personal CSS. */
export function setAppearance(appearance: Appearance) {
	if (session.info) session.info.appearance = appearance;
}
