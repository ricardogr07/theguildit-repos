#!/bin/sh
set -eu
# psql variables quote SQL literals; passwords never become SQL source text.
reader_password=$(cat /run/secrets/db_reader_password)
writer_password=$(cat /run/secrets/db_writer_password)
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 \
  --set=reader_password="$reader_password" --set=writer_password="$writer_password" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE guildit FROM PUBLIC;
CREATE ROLE guildit_reader LOGIN PASSWORD :'reader_password';
CREATE ROLE guildit_writer LOGIN PASSWORD :'writer_password';
GRANT CONNECT ON DATABASE guildit TO guildit_reader, guildit_writer;
GRANT USAGE ON SCHEMA public TO guildit_reader, guildit_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO guildit_reader;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO guildit_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO guildit_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO guildit_writer;
SQL
