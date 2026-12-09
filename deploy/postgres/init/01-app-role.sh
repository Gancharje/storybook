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
# docs/runbook.md, step 4). The heredoc is QUOTED, so the shell hands the
# statements to psql untouched -- its expansion broke on a password with a
# quote or a dollar (found by the second review) -- and psql reads the value
# out of its own environment (\getenv, psql 17) and pastes it into the SQL
# already quoted (quote_literal of :'app_password'). Nothing of the password
# touches a command line or the text of a statement unquoted. The CREATE is
# emitted only when the role is not there yet (\gexec runs what the SELECT
# prints): the script can be run again on a data directory that an older
# deployment of this stack made (docs/runbook.md, step 4), and the grants
# after it are theirs to repeat.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-'EOSQL'
    \getenv app_password POSTGRES_APP_PASSWORD
    SELECT 'CREATE ROLE travelbook_app LOGIN PASSWORD ' || quote_literal(:'app_password')
        WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'travelbook_app') \gexec
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO travelbook_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO travelbook_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO travelbook_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
        GRANT USAGE, SELECT ON SEQUENCES TO travelbook_app;
EOSQL
