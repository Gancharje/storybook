#!/bin/bash
# The role of the application, made when PostgreSQL initialises an empty data
# directory (docker-entrypoint-initdb.d runs scripts like this one once, on
# the first start). web and worker connect as this role; migrate, the backups
# and the restores connect as the owner (travelbook), which keeps CREATE and
# ALTER. The role can read, insert, update and delete, and nothing else: it
# owns no table, it cannot create roles or databases, and it cannot disable
# the written-once triggers of the schema (ADR-0032, ADR-0033). The last two
# statements let the owner hand the same grants to every table and sequence a
# later migration adds.
#
# The password comes from the environment of the container
# (POSTGRES_APP_PASSWORD, made on the server like POSTGRES_PASSWORD,
# docs/runbook.md, step 4) and reaches PostgreSQL through this standard
# input, never through a command line.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE ROLE travelbook_app LOGIN PASSWORD '$POSTGRES_APP_PASSWORD';
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO travelbook_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO travelbook_app;
    ALTER DEFAULT PRIVILEGES FOR ROLE $POSTGRES_USER IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO travelbook_app;
    ALTER DEFAULT PRIVILEGES FOR ROLE $POSTGRES_USER IN SCHEMA public
        GRANT USAGE, SELECT ON SEQUENCES TO travelbook_app;
EOSQL
