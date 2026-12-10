/** Where to go after signing in: the login page's `next` parameter, when it is a
 * page of this site (the server sends members-only pages here with one). Any
 * other site, or none, gives null. */
export function returnPath(url: {
	origin: string;
	searchParams: { get(name: string): string | null };
}): string | null {
	const next = url.searchParams.get('next');
	if (!next?.startsWith('/')) return null;
	const target = new URL(next, url.origin);
	return target.origin === url.origin ? target.pathname + target.search + target.hash : null;
}
