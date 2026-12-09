-- The subset of TMDB-Service's schema (v1.4.0 plus its episode-groups change)
-- that enc0re.catalog.sync reads.
-- Column names and types follow tmdb_service/models/movies.py and series.py.
-- Keep in sync with docs/reference/decisions/0001-catalog-boundary.md ("The interface").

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
    vote_count bigint,
    overview text,
    tagline varchar,
    vote_average double precision,
    status varchar(64),
    runtime integer,
    origin_country varchar
);

CREATE TABLE movie_genres_assoc (
    movie_id bigint REFERENCES movie(id) ON DELETE CASCADE,
    genre_id bigint REFERENCES movie_genres(id) ON DELETE CASCADE,
    PRIMARY KEY (movie_id, genre_id)
);

CREATE TABLE movie_release_dates (
    id bigint PRIMARY KEY,
    movie_id bigint REFERENCES movie(id) ON DELETE CASCADE,
    iso_3166_1 varchar,
    type integer,
    release_date timestamp
);

CREATE TABLE series_last_episode_to_air (
    id bigint PRIMARY KEY,
    season_number integer,
    episode_number integer,
    episode_type varchar,
    air_date timestamp
);

CREATE TABLE series_next_episode_to_air (
    id bigint PRIMARY KEY,
    season_number integer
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
    vote_count bigint,
    overview text,
    tagline varchar,
    vote_average double precision,
    status varchar(64),
    number_of_episodes integer,
    origin_country varchar,
    type varchar,
    last_air_date timestamp,
    last_episode_to_air_id bigint REFERENCES series_last_episode_to_air(id),
    next_episode_to_air_id bigint REFERENCES series_next_episode_to_air(id)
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

-- Episode groups (TMDB-Service branch episode-groups, migration 0004). Optional:
-- the projection stays empty when a TMDB-Service doesn't have them.
CREATE TABLE series_episode_groups (
    id varchar(64) PRIMARY KEY,
    name varchar,
    description varchar,
    type smallint,
    episode_count integer,
    group_count integer,
    network_id bigint,
    series_id bigint REFERENCES series(id) ON DELETE CASCADE
);

CREATE TABLE series_episode_group_parts (
    id varchar(64) PRIMARY KEY,
    name varchar,
    part_order integer,
    locked boolean,
    episode_count integer,
    first_season_number integer,
    first_episode_number integer,
    last_season_number integer,
    last_episode_number integer,
    air_date timestamp,
    group_id varchar(64) REFERENCES series_episode_groups(id) ON DELETE CASCADE
);
