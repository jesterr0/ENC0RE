#!/bin/sh
# Runs once when the bundled TMDB-Service database is first initialized
# (mounted into /docker-entrypoint-initdb.d). Creates the read-only role the
# enc0re worker uses. Default privileges cover the tables TMDB-Service creates
# later, including the ones it swaps in after every full sweep.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
	CREATE ROLE enc0re_reader LOGIN PASSWORD '${ENC0RE_READER_PASSWORD}';
	GRANT CONNECT ON DATABASE "${POSTGRES_DB}" TO enc0re_reader;
	GRANT USAGE ON SCHEMA public TO enc0re_reader;
	GRANT SELECT ON ALL TABLES IN SCHEMA public TO enc0re_reader;
	ALTER DEFAULT PRIVILEGES FOR ROLE "${POSTGRES_USER}" IN SCHEMA public
	    GRANT SELECT ON TABLES TO enc0re_reader;
SQL
