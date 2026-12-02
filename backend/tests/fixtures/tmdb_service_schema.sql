-- The subset of TMDB-Service's schema (v1.4.0) that enc0re.catalog.sync reads.
-- Column names and types follow tmdb_service/models/movies.py and series.py.
-- Keep in sync with docs/decisions/0001-catalog-boundary.md ("The interface").

CREATE TABLE movie_genres (id bigint PRIMARY KEY, name varchar(255));
CREATE TABLE series_genres (id bigint PRIMARY KEY, name varchar(255));

CREATE TABLE movie (
    id bigint PRIMARY KEY,
    imdb_id varchar(12),
    original_language varchar(64),
    original_title varchar,
    popularity double precision,
    poster_path varchar(255),
    release_date timestamp,
    title varchar,
    vote_count bigint
);

CREATE TABLE movie_genres_assoc (
    movie_id bigint REFERENCES movie(id) ON DELETE CASCADE,
    genre_id bigint REFERENCES movie_genres(id) ON DELETE CASCADE,
    PRIMARY KEY (movie_id, genre_id)
);

CREATE TABLE series (
    id bigint PRIMARY KEY,
    first_air_date timestamp,
    imdb_id varchar(12),
    name varchar,
    original_language varchar(64),
    original_name varchar,
    popularity double precision,
    poster_path varchar(255),
    vote_count bigint
);

CREATE TABLE series_genres_assoc (
    series_id bigint REFERENCES series(id) ON DELETE CASCADE,
    genre_id bigint REFERENCES series_genres(id) ON DELETE CASCADE,
    PRIMARY KEY (series_id, genre_id)
);

CREATE TABLE series_seasons (
    id bigint PRIMARY KEY,
    air_date timestamp,
    episode_count integer,
    name varchar,
    season_number integer,
    series_id bigint REFERENCES series(id) ON DELETE CASCADE
);
