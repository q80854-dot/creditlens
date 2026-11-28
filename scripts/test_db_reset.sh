#!/usr/bin/env bash
# Recreate the isolated test database and apply migrations as the owner (migration) role.
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/dev_db.sh reset-test >/dev/null
CREDITLENS_DB_NAME=creditlens_test CREDITLENS_DB_ROLE=migrate .venv/bin/python manage.py migrate -v0
echo "creditlens_test migrated"
