// Thin client for the backend JSON API (/api). Unsafe requests carry the
// session's CSRF token, or a placeholder before login (see backend web/deps.py).

export interface User {
	id: number;
	username: string;
	role: 'manager' | 'member';
}

export interface SessionInfo {
	user: User | null;
	csrf_token: string | null;
	needs_setup: boolean;
	group_name: string;
}

export interface BrowseItem {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	title: string | null;
	release_date: string | null;
	popularity: number | null;
	poster_path: string | null;
	season_number: number | null;
	season_name: string | null;
	episode_count: number | null;
	state: 'open' | 'claimed' | 'released';
	claimed_by: string | null;
}

export interface BrowsePage {
	total: number;
	page: number;
	page_size: number;
	items: BrowseItem[];
}

export interface Genre {
	id: number;
	name: string | null;
}

export interface Variant {
	key: string;
	label: string;
}

export interface CatalogStatus {
	configured: boolean;
	requested_at: string | null;
	last_started_at: string | null;
	last_success_at: string | null;
	last_error_at: string | null;
	last_error: string | null;
	title_count: number | null;
	season_count: number | null;
	duration_seconds: number | null;
}

export class ApiError extends Error {
	constructor(
		public status: number,
		message: string
	) {
		super(message);
	}
}

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
	csrfToken = token;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
	const headers: Record<string, string> = { Accept: 'application/json' };
	if (method !== 'GET') headers['X-CSRF-Token'] = csrfToken ?? 'anonymous';
	if (body !== undefined) headers['Content-Type'] = 'application/json';

	const res = await fetch(`/api${path}`, {
		method,
		headers,
		body: body === undefined ? undefined : JSON.stringify(body),
		credentials: 'same-origin'
	});
	if (res.status === 204) return undefined as T;
	const data = await res.json().catch(() => null);
	if (!res.ok) {
		const detail = data?.detail;
		const message =
			typeof detail === 'string'
				? detail
				: Array.isArray(detail)
					? detail.map((d: { msg?: string }) => d.msg).join(' ')
					: `Request failed (${res.status})`;
		throw new ApiError(res.status, message);
	}
	return data as T;
}

export const api = {
	session: () => request<SessionInfo>('GET', '/session'),
	setup: (group_name: string, username: string, password: string) =>
		request<SessionInfo>('POST', '/setup', { group_name, username, password }),
	login: (username: string, password: string) =>
		request<SessionInfo>('POST', '/auth/login', { username, password }),
	logout: () => request<void>('POST', '/auth/logout'),
	browse: (params: URLSearchParams) => request<BrowsePage>('GET', `/browse?${params}`),
	genres: (mediaType: string) =>
		request<Genre[]>('GET', `/genres?media_type=${encodeURIComponent(mediaType)}`),
	variants: () => request<Variant[]>('GET', '/variants'),
	catalogStatus: () => request<CatalogStatus>('GET', '/catalog/status'),
	requestCatalogRefresh: () => request<CatalogStatus>('POST', '/catalog/refresh')
};
