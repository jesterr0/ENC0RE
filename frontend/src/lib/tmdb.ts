// TMDB image URLs. Paths come from the catalog (`poster_path`, e.g. "/abc.jpg").
// Images load straight from TMDB's CDN; the footer carries the attribution TMDB
// requires for that.

const IMAGE_BASE = 'https://image.tmdb.org/t/p';

/** Poster widths TMDB serves; used for srcset. */
const POSTER_WIDTHS = [92, 154, 185, 342, 500] as const;

export function posterUrl(path: string, width: (typeof POSTER_WIDTHS)[number] = 342) {
	return `${IMAGE_BASE}/w${width}${path}`;
}

export function posterSrcset(path: string) {
	return POSTER_WIDTHS.map((w) => `${posterUrl(path, w)} ${w}w`).join(', ');
}

export function tmdbPage(mediaType: 'movie' | 'tv', tmdbId: number) {
	return `https://www.themoviedb.org/${mediaType}/${tmdbId}`;
}

export function imdbPage(imdbId: string) {
	return `https://www.imdb.com/title/${encodeURIComponent(imdbId)}/`;
}
