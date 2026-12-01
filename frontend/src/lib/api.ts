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

export type Role = 'manager' | 'member';

export interface Member {
	id: number;
	username: string;
	role: Role;
	is_active: boolean;
	created_at: string;
	last_login_at: string | null;
	active_claims: number;
}

export interface Invite {
	id: number;
	role: Role;
	note: string | null;
	status: 'pending' | 'used' | 'revoked' | 'expired';
	created_at: string;
	expires_at: string;
	created_by: string | null;
	used_by: string | null;
}

export interface IssuedLink {
	id: number;
	path: string;
	expires_at: string;
}

export interface LinkInfo {
	kind: 'invite' | 'password_reset';
	role: Role | null;
	username: string | null;
	group_name: string;
}

export interface ValueDef {
	key: string;
	label: string;
}

export interface AttributeDef {
	key: string;
	label: string;
	values: ValueDef[];
	default: string | null;
}

export interface ProfileDef {
	attributes: AttributeDef[];
	variants: Record<string, string>[];
}

export interface ProfileVariant {
	key: string;
	label: string;
	assignment: Record<string, string>;
}

export type Scope = 'movie' | 'season';

export interface Group {
	name: string;
	scopes: Scope[];
	profile: { version: number; definition: ProfileDef; variants: ProfileVariant[] };
}

export interface ReviewItem {
	claim_id: number;
	variant_key: string;
	reason: 'collision' | 'not_in_profile';
	proposed_key: string | null;
	member: string | null;
	title: string | null;
	media_type: string | null;
	season_number: number | null;
}

export interface ProfileChange {
	version: number;
	rekeyed_claims: number;
	rekeyed_releases: number;
	review: ReviewItem[];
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
	requestCatalogRefresh: () => request<CatalogStatus>('POST', '/catalog/refresh'),

	members: () => request<Member[]>('GET', '/members'),
	updateMember: (id: number, patch: { role?: Role; is_active?: boolean }) =>
		request<Member>('PATCH', `/members/${id}`, patch),
	issuePasswordReset: (id: number, hours = 24) =>
		request<IssuedLink>('POST', `/members/${id}/password-reset`, { hours }),
	invites: () => request<Invite[]>('GET', '/invites'),
	createInvite: (role: Role, days: number, note: string) =>
		request<IssuedLink>('POST', '/invites', { role, days, note: note || null }),
	revokeInvite: (id: number) => request<void>('POST', `/invites/${id}/revoke`),

	group: () => request<Group>('GET', '/group'),
	updateGroup: (patch: { name?: string; scopes?: Scope[] }) =>
		request<Group>('PATCH', '/group', patch),
	previewProfile: (def: ProfileDef) =>
		request<ProfileChange>('POST', '/variant-profile/preview', def),
	applyProfile: (def: ProfileDef) => request<ProfileChange>('PUT', '/variant-profile', def),
	profileReview: () => request<ReviewItem[]>('GET', '/variant-profile/review'),

	linkInfo: (token: string) => request<LinkInfo>('GET', `/links/${encodeURIComponent(token)}`),
	acceptInvite: (token: string, username: string, password: string) =>
		request<SessionInfo>('POST', `/invites/accept/${encodeURIComponent(token)}`, {
			username,
			password
		}),
	resetPassword: (token: string, password: string) =>
		request<SessionInfo>('POST', `/password-reset/${encodeURIComponent(token)}`, { password })
};
