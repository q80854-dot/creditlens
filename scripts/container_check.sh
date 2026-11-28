#!/usr/bin/env bash
# SEC20 / container hardening verification against the running local compose stack. Output is sanitized.
set -uo pipefail
cd "$(dirname "$0")/.."
out=${1:-artifacts/security/container_check.txt}
mkdir -p artifacts/security
pass=0; fail=0
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then echo "PASS $name" | tee -a "$out"; pass=$((pass+1)); else echo "FAIL $name" | tee -a "$out"; fail=$((fail+1)); fi; }
notok() { ! "$@"; }
: > "$out"
echo "# container_check $(date -u +%FT%TZ) docker $(docker version --format '{{.Server.Version}}')" >> "$out"
ex() { docker compose exec -T app "$@"; }
check "app runs as uid 10001 (non-root)" bash -c '[ "$(docker compose exec -T app id -u)" = "10001" ]'
check "app rootfs read-only" notok ex sh -c 'touch /app/pwned'
check "app effective capabilities = 0" bash -c 'docker compose exec -T app grep -q "CapEff:\s*0000000000000000" /proc/1/status'
check "app no-new-privileges" bash -c 'docker compose exec -T app grep -q "NoNewPrivs:\s*1" /proc/1/status'
check "no docker socket in app" notok ex test -e /var/run/docker.sock
check "app port bound to host loopback only" bash -c 'docker compose port app 8000 | grep -qx "127.0.0.1:8000"'
check "db has no published host port" bash -c '[ "$(docker inspect creditlens-db-1 --format "{{json .HostConfig.PortBindings}}")" = "{}" ]'
check "host cannot reach db on 127.0.0.1:5432" notok timeout 3 bash -c 'echo > /dev/tcp/127.0.0.1/5432'
check "app DNS egress blocked" notok ex python -c "import socket;socket.getaddrinfo('pypi.org',443)"
check "app HTTP egress blocked (direct IP)" notok ex python -c "import socket;s=socket.create_connection(('1.1.1.1',443),timeout=4)"
check "db egress blocked (internal network)" notok docker compose exec -T db bash -c 'timeout 4 bash -c "echo > /dev/tcp/1.1.1.1/443"'
check "app can reach db (runtime role)" ex python manage.py shell -c "from django.db import connection;c=connection.cursor();c.execute('select current_user');assert c.fetchone()[0]=='creditlens_app'"
check "runtime role not superuser/bypassrls in container DB" ex python manage.py shell -c "from django.db import connection;c=connection.cursor();c.execute('select rolsuper or rolbypassrls from pg_roles where rolname=current_user');assert c.fetchone()[0] is False"
check "secrets not baked into image" notok docker run --rm --entrypoint sh creditlens-app:local -c 'ls /app/secrets /run/secrets-all/app/django_secret_key'
check "no package manager / research venv in runtime image" notok docker run --rm --entrypoint sh creditlens-app:local -c 'ls /app/.venv-research /opt/venv/bin/pip /usr/local/bin/pip 2>/dev/null | grep -q .'
check "login page served over loopback" bash -c '[ "$(curl -s -o /dev/null -w %{http_code} http://127.0.0.1:8000/login)" = "200" ]'
echo "# summary pass=$pass fail=$fail" | tee -a "$out"
[ "$fail" -eq 0 ]
