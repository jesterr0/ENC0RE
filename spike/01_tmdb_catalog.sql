-- Milestone 0 spike: synthetic TMDB-Service catalog at real scale.
-- Run against database spike_tmdb. Column names and types match the subset of
-- TMDB-Service's schema the claims app would read (tmdb_service/models/*.py).
-- Indexes match what TMDB-Service creates: primary keys only (plus its
-- trigram title indexes, omitted here because the spike does not search titles).
-- Scale: 1,000,000 movies, 200,000 series, ~1.17M seasons. The season count is
-- roughly 2-3x real TMDB on purpose, as a worst case for season queries.

DROP TABLE IF EXISTS movie_genres_assoc, movie_genres, movie,
    series_genres_assoc, series_genres, series_seasons, series CASCADE;

SELECT setseed(0.42);

CREATE TABLE movie_genres (id bigint PRIMARY KEY, name varchar(255));
CREATE TABLE series_genres (id bigint PRIMARY KEY, name varchar(255));

-- Real TMDB genre ids. Weight = relative share of titles carrying the genre.
INSERT INTO movie_genres (id, name) VALUES
 (28,'Action'),(12,'Adventure'),(16,'Animation'),(35,'Comedy'),(80,'Crime'),
 (99,'Documentary'),(18,'Drama'),(10751,'Family'),(14,'Fantasy'),(36,'History'),
 (27,'Horror'),(10402,'Music'),(9648,'Mystery'),(10749,'Romance'),
 (878,'Science Fiction'),(10770,'TV Movie'),(53,'Thriller'),(10752,'War'),(37,'Western');
INSERT INTO series_genres (id, name) VALUES
 (10759,'Action & Adventure'),(16,'Animation'),(35,'Comedy'),(80,'Crime'),
 (99,'Documentary'),(18,'Drama'),(10751,'Family'),(10762,'Kids'),(9648,'Mystery'),
 (10763,'News'),(10764,'Reality'),(10765,'Sci-Fi & Fantasy'),(10766,'Soap'),
 (10767,'Talk'),(10768,'War & Politics'),(37,'Western');

CREATE TABLE movie (
    id bigint PRIMARY KEY,
    imdb_id varchar(12),
    original_language varchar(64),
    original_title varchar,
    popularity double precision,
    poster_path varchar(255),
    release_date timestamp,
    runtime integer,
    status varchar,
    title varchar,
    vote_average double precision,
    vote_count bigint
);

-- Popularity follows a long tail: most titles are near zero.
INSERT INTO movie
SELECT g,
       CASE WHEN random() < 0.6 THEN 'tt' || lpad((g * 7)::text, 7, '0') END,
       (ARRAY['en','en','en','fr','ja','de','es','ko','it','zh'])[1 + floor(random()*10)::int],
       'Movie ' || g,
       round((power(random(), 8) * 500)::numeric, 3)::float8,
       '/p' || g || '.jpg',
       timestamp '1920-01-01' + (random() * 38000) * interval '1 day',
       60 + floor(random()*120)::int,
       'Released',
       'Movie ' || g,
       round((random()*10)::numeric, 1)::float8,
       floor(power(random(), 6) * 30000)::bigint
FROM generate_series(1, 1000000) g;

CREATE TABLE movie_genres_assoc (
    movie_id bigint REFERENCES movie(id) ON DELETE CASCADE,
    genre_id bigint REFERENCES movie_genres(id) ON DELETE CASCADE,
    PRIMARY KEY (movie_id, genre_id)
);

-- 1 to 3 genres per movie, skewed toward Drama, Comedy, Documentary.
WITH weights(genre_id, w) AS (VALUES
 (18,22),(35,16),(99,14),(53,7),(27,6),(28,6),(10749,5),(80,4),(16,4),(10751,3),
 (12,3),(10770,3),(14,2),(878,2),(9648,2),(10402,2),(36,1),(10752,1),(37,1)),
cum AS (
  SELECT genre_id,
         sum(w) OVER (ORDER BY genre_id) - w AS lo,
         sum(w) OVER (ORDER BY genre_id) AS hi,
         sum(w) OVER () AS total
  FROM weights),
picks AS (
  SELECT m.id AS movie_id, random() AS r
  FROM movie m CROSS JOIN LATERAL (
    -- the reference to m.id forces per-row evaluation of random()
    SELECT k FROM generate_series(1, 3) k WHERE k = 1 OR random() < 0.45 + 0 * m.id) x)
INSERT INTO movie_genres_assoc
SELECT DISTINCT p.movie_id, c.genre_id
FROM picks p JOIN cum c ON p.r * c.total >= c.lo AND p.r * c.total < c.hi;

CREATE TABLE series (
    id bigint PRIMARY KEY,
    first_air_date timestamp,
    imdb_id varchar(12),
    in_production boolean,
    last_air_date timestamp,
    name varchar,
    number_of_episodes integer,
    number_of_seasons integer,
    original_language varchar(64),
    original_name varchar,
    popularity double precision,
    poster_path varchar(255),
    status varchar,
    vote_average double precision,
    vote_count bigint
);

-- Series ids start at 1, so every series id also exists as a movie id.
-- Seasons per series: mostly 1, long tail up to 40.
INSERT INTO series
SELECT g,
       timestamp '1950-01-01' + (random() * 27000) * interval '1 day',
       CASE WHEN random() < 0.5 THEN 'tt' || lpad((g * 11 + 3)::text, 7, '0') END,
       random() < 0.15,
       NULL,
       'Series ' || g,
       NULL,
       LEAST(40, 1 + floor(power(random(), 4) * 25)::int),
       (ARRAY['en','en','en','ja','ko','es','de','fr','zh','pt'])[1 + floor(random()*10)::int],
       'Series ' || g,
       round((power(random(), 8) * 400)::numeric, 3)::float8,
       '/s' || g || '.jpg',
       'Returning Series',
       round((random()*10)::numeric, 1)::float8,
       floor(power(random(), 6) * 20000)::bigint
FROM generate_series(1, 200000) g;

CREATE TABLE series_genres_assoc (
    series_id bigint REFERENCES series(id) ON DELETE CASCADE,
    genre_id bigint REFERENCES series_genres(id) ON DELETE CASCADE,
    PRIMARY KEY (series_id, genre_id)
);

WITH weights(genre_id, w) AS (VALUES
 (18,20),(35,16),(10764,10),(99,9),(16,8),(80,6),(10759,6),(10765,5),(10751,4),
 (10766,4),(10767,3),(9648,3),(10762,2),(10763,2),(10768,1),(37,1)),
cum AS (
  SELECT genre_id,
         sum(w) OVER (ORDER BY genre_id) - w AS lo,
         sum(w) OVER (ORDER BY genre_id) AS hi,
         sum(w) OVER () AS total
  FROM weights),
picks AS (
  SELECT s.id AS series_id, random() AS r
  FROM series s CROSS JOIN LATERAL (
    -- the reference to s.id forces per-row evaluation of random()
    SELECT k FROM generate_series(1, 3) k WHERE k = 1 OR random() < 0.45 + 0 * s.id) x)
INSERT INTO series_genres_assoc
SELECT DISTINCT p.series_id, c.genre_id
FROM picks p JOIN cum c ON p.r * c.total >= c.lo AND p.r * c.total < c.hi;

CREATE TABLE series_seasons (
    id bigint PRIMARY KEY,
    air_date timestamp,
    episode_count integer,
    name varchar,
    season_number integer,
    series_id bigint REFERENCES series(id) ON DELETE CASCADE
);

-- Season 0 (specials) exists for ~20% of series, as on TMDB.
INSERT INTO series_seasons
SELECT row_number() OVER (),
       s.first_air_date + (n * 365) * interval '1 day',
       6 + floor(random()*18)::int,
       CASE WHEN n = 0 THEN 'Specials' ELSE 'Season ' || n END,
       n,
       s.id
FROM series s
CROSS JOIN LATERAL generate_series(
    CASE WHEN random() < 0.2 THEN 0 ELSE 1 END, s.number_of_seasons) n;

ANALYZE;

SELECT 'movie' t, count(*) FROM movie
UNION ALL SELECT 'movie_genres_assoc', count(*) FROM movie_genres_assoc
UNION ALL SELECT 'series', count(*) FROM series
UNION ALL SELECT 'series_genres_assoc', count(*) FROM series_genres_assoc
UNION ALL SELECT 'series_seasons', count(*) FROM series_seasons;
