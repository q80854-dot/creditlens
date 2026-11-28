#!/usr/bin/env bash
# Prepare per-container copies of the local secrets with the owning UID each container runs as
# (file secrets are bind-mounted in non-swarm compose, so host ownership/mode applies).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/init_secrets.py >/dev/null
install -d -m 0700 secrets/docker/app secrets/docker/db
for f in django_secret_key mfa_fernet_key db_owner_password db_app_password db_ro_password; do
  install -m 0400 -o 10001 -g 10001 "secrets/$f" "secrets/docker/app/$f"; done
for f in db_superuser_password db_owner_password db_app_password db_ro_password db_backup_password; do
  [ -f "secrets/$f" ] || python3 -c "import secrets;print(secrets.token_urlsafe(32),end='')" > "secrets/$f"
  chmod 0600 "secrets/$f"; install -m 0400 -o 999 -g 999 "secrets/$f" "secrets/docker/db/$f"; done
chown 10001:10001 secrets/docker/app; chown 999:999 secrets/docker/db
echo "docker secrets prepared"
