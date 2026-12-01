#!/bin/sh
# Runs once when the bundled TMDB-Service database is first initialized
# (mounted into /docker-entrypoint-initdb.d). Creates the read-only role the
# claims worker uses. Default privileges cover the tables TMDB-Service creates
# later, including the ones it swaps in after every full sweep.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
	CREATE ROLE claims_reader LOGIN PASSWORD '${CLAIMS_READER_PASSWORD}';
	GRANT CONNECT ON DATABASE "${POSTGRES_DB}" TO claims_reader;
	GRANT USAGE ON SCHEMA public TO claims_reader;
	GRANT SELECT ON ALL TABLES IN SCHEMA public TO claims_reader;
	ALTER DEFAULT PRIVILEGES FOR ROLE "${POSTGRES_USER}" IN SCHEMA public
	    GRANT SELECT ON TABLES TO claims_reader;
SQL
