# Spike results

Median of 5 warm runs, milliseconds. Page size 50. `—` = timed out (120 s).

| Query | A | A+ | B | C |
| --- | --- | --- | --- | --- |
| tv Drama needs 1080p, page 1 | 122.5 | 51.1 | 2.0 | 339.7 |
| tv Drama needs 1080p, page 20 | 122.3 | 55.5 | 41.2 | 337.7 |
| tv Drama needs 1080p, page 200 | 142.3 | 97.1 | 131.3 | 387.4 |
| tv Drama needs 1080p, total count | 118.3 | 102.6 | 104.9 | 316.7 |
| tv Western needs 1080p, page 1 | 78.3 | 33.8 | 47.9 | 128.2 |
| tv Drama has 1080p, needs 2160p (suggestions) | 95.2 | 30.0 | 44.4 | 964.1 |
| movie Drama needs 2160p, page 1 | 1,440.3 | 1,402.7 | 1.9 | 500.0 |
| movie Drama needs 2160p, page 200 | 1,454.2 | 1,404.9 | 146.2 | 632.8 |
| movie Thriller 2000-2010 needs 2160p, page 1 | 70.1 | 65.6 | 4.3 | 141.7 |
| movie all needs 1080p, page 1 | 107.2 | 108.7 | 1.7 | 431.3 |
| movie all needs 1080p, total count | 72.3 | 65.8 | 101.5 | 378.0 |

## Projection refresh (option B)

- copy catalog_title_new: 2.0 s
- copy catalog_title_genre_new: 2.9 s
- copy catalog_season_new: 1.8 s
- index + analyze: 13.3 s
- swap: 0.04 s
- total: 20.0 s
- size: 503 MB

## Correctness

All options returned identical rows.
