#!/usr/bin/env bash
# Local PostgreSQL 16 cluster for synthetic development data.
# Listens ONLY on a unix socket (listen_addresses=''), no TCP port at all.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PGBIN="${PGBIN:-/usr/lib/postgresql/16/bin}"
PGDATA="${CREDITLENS_PGDATA:-/var/lib/creditlens-pg/data}"
SOCK="${CREDITLENS_PGSOCK:-/var/run/creditlens-pg}"
PGUSER_OS=postgres
cmd="${1:-start}"

as_pg() { su -s /bin/bash "$PGUSER_OS" -c "$*"; }
psql_su() { su -s /bin/bash "$PGUSER_OS" -c "$PGBIN/psql -h $SOCK -X -q -v ON_ERROR_STOP=1 $*"; }

init() {
  python3 "$ROOT/scripts/init_secrets.py"
  mkdir -p "$(dirname "$PGDATA")" "$SOCK"; chown "$PGUSER_OS" "$(dirname "$PGDATA")" "$SOCK"; chmod 0750 "$SOCK"
  if [ ! -f "$PGDATA/PG_VERSION" ]; then
    as_pg "$PGBIN/initdb -D $PGDATA --auth-local=peer --auth-host=reject --encoding=UTF8 --locale=C.UTF-8 --data-checksums" >/dev/null
    cat >> "$PGDATA/postgresql.conf" <<CONF
listen_addresses = ''
unix_socket_directories = '$SOCK'
unix_socket_permissions = 0770
password_encryption = 'scram-sha-256'
log_connections = on
log_disconnections = on
timezone = 'UTC'
CONF
    cat > "$PGDATA/pg_hba.conf" <<HBA
# TYPE  DATABASE USER      METHOD
local   all      postgres  peer
local   all      all       scram-sha-256
HBA
  fi
  start
  # Roles (idempotent). Passwords come from secret files via psql variables, never argv.
  for spec in "creditlens_owner:db_owner_password:NOBYPASSRLS" "creditlens_app:db_app_password:NOBYPASSRLS" \
              "creditlens_ro:db_ro_password:NOBYPASSRLS" "creditlens_backup:db_backup_password:BYPASSRLS"; do
    role="${spec%%:*}"; rest="${spec#*:}"; file="${rest%%:*}"; rls="${rest#*:}"
    pw="$(cat "$ROOT/secrets/$file")"
    # secret is sent over stdin (not argv / not shell history)
    { printf '\\set pw %s\n' "$pw"
      printf '%s\n' "SELECT 'CREATE ROLE $role' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='$role')\\gexec"
      printf '%s\n' "ALTER ROLE $role LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION $rls PASSWORD :'pw';"
    } | su -s /bin/bash "$PGUSER_OS" -c "$PGBIN/psql -h $SOCK -X -q -v ON_ERROR_STOP=1 -d postgres" >/dev/null
  done
  psql_su -d postgres -c "\"ALTER ROLE creditlens_app SET statement_timeout='15s'; ALTER ROLE creditlens_ro SET statement_timeout='5s'; ALTER ROLE creditlens_ro SET default_transaction_read_only=on;\""
  for db in creditlens creditlens_test; do
    createdb "$db"
  done
  echo "db ready (unix socket $SOCK, no TCP listener)"
}

createdb() {
  local db="$1"
  if ! psql_su -d postgres -tAc "\"SELECT 1 FROM pg_database WHERE datname='$db'\"" | grep -q 1; then
    psql_su -d postgres -c "\"CREATE DATABASE $db OWNER creditlens_owner\""
  fi
  psql_su -d "$db" -c "\"REVOKE ALL ON DATABASE $db FROM PUBLIC; GRANT CONNECT ON DATABASE $db TO creditlens_app, creditlens_ro, creditlens_backup; REVOKE CREATE ON SCHEMA public FROM PUBLIC; ALTER SCHEMA public OWNER TO creditlens_owner;\""
}

start() { as_pg "$PGBIN/pg_ctl -D $PGDATA -l $PGDATA/server.log -w status" >/dev/null 2>&1 || as_pg "$PGBIN/pg_ctl -D $PGDATA -l $PGDATA/server.log -w start" >/dev/null; echo "postgres running"; }
stop() { as_pg "$PGBIN/pg_ctl -D $PGDATA -w stop" || true; }
reset_test() {
  psql_su -d postgres -c "\"DROP DATABASE IF EXISTS creditlens_test WITH (FORCE)\""
  createdb creditlens_test
}

case "$cmd" in
  init) init ;;
  start) start ;;
  stop) stop ;;
  reset-test) reset_test ;;
  createdb) createdb "$2" ;;
  psql) shift; psql_su "$@" ;;
  *) echo "usage: $0 {init|start|stop|reset-test|createdb NAME}"; exit 2 ;;
esac
