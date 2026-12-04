// Shared helpers for the forum pages (docs/scope/forum.md).
import type { ForumLink, ForumLinkFields, ForumTopicRow } from './api.ts';
import { session } from './session.svelte.ts';

/** A topic's page; `params` such as "unread=1" or "post=12". */
export function topicHref(topic: Pick<ForumTopicRow, 'id' | 'category'>, params = ''): string {
	return `/forum/${topic.category.slug}/${topic.id}${params ? `?${params}` : ''}`;
}

/** "The Show (2020) · Season 2" for a topic's linked title. */
export function linkLabel(link: ForumLink): string {
	const name = link.title ?? `${link.media_type === 'tv' ? 'Series' : 'Movie'} ${link.tmdb_id}`;
	const year = link.year ? ` (${link.year})` : '';
	const season = link.season === null ? '' : ` · ${link.season === 0 ? 'Specials' : `Season ${link.season}`}`;
	return `${name}${year}${season}`;
}

/** The title page a link points at. */
export function titleHref(link: ForumLinkFields): string {
	return `/title/${link.media_type}/${link.tmdb_id}`;
}

/** Keep the nav badge in step without reloading the session. */
export function setUnread(unread: number) {
	if (session.info) session.info.forum_unread = unread;
}
