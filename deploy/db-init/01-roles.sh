#!/bin/bash
# Runs once on first DB init inside the postgres container. Passwords are read from mounted secret files.
set -euo pipefail
run() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$1"; }
{
  for spec in creditlens_owner:db_owner_password:NOBYPASSRLS creditlens_app:db_app_password:NOBYPASSRLS \
              creditlens_ro:db_ro_password:NOBYPASSRLS creditlens_backup:db_backup_password:BYPASSRLS; do
    IFS=: read -r role file rls <<<"$spec"
    printf '\\set pw %s\n' "$(cat "/run/secrets-all/db/$file")"
    printf "CREATE ROLE %s LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION %s PASSWORD :'pw';\n" "$role" "$rls"
  done
  echo "ALTER ROLE creditlens_app SET statement_timeout='15s';"
  echo "ALTER ROLE creditlens_ro SET statement_timeout='5s'; ALTER ROLE creditlens_ro SET default_transaction_read_only=on;"
  echo "CREATE DATABASE creditlens OWNER creditlens_owner;"
} | run postgres
echo "REVOKE ALL ON DATABASE creditlens FROM PUBLIC; GRANT CONNECT ON DATABASE creditlens TO creditlens_owner, creditlens_app, creditlens_ro, creditlens_backup;
REVOKE CREATE ON SCHEMA public FROM PUBLIC; ALTER SCHEMA public OWNER TO creditlens_owner;" | run creditlens
