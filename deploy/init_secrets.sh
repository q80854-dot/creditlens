#!/bin/sh
# One-shot (runs as root inside the init container): generate per-install random secrets into the named
# volume, with owner-only permissions for the container users that need them. Never prints values.
set -eu
umask 077
mkdir -p /secrets/app /secrets/db
CREDITLENS_SECRETS_DIR=/secrets/app python /app/scripts/init_secrets.py >/dev/null
[ -f /secrets/db/db_superuser_password ] || python -c "import secrets,sys;sys.stdout.write(secrets.token_urlsafe(32))" > /secrets/db/db_superuser_password
for f in db_owner_password db_app_password db_ro_password db_backup_password; do cp /secrets/app/$f /secrets/db/$f; done
rm -f /secrets/app/db_backup_password   # app containers never need the BYPASSRLS backup credential
chown -R 10001:10001 /secrets/app && chmod 700 /secrets/app
for f in django_secret_key mfa_fernet_key db_owner_password db_app_password db_ro_password; do chmod 400 "/secrets/app/$f"; done
[ -f /secrets/app/demo_credentials.json ] && chmod 600 /secrets/app/demo_credentials.json   # seed must be able to rewrite it
chown -R 999:999 /secrets/db && chmod 700 /secrets/db && chmod 400 /secrets/db/*
echo "secrets ready (values not shown)"
