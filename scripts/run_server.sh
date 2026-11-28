#!/usr/bin/env bash
# Loopback-only app server (unencrypted HTTP; never expose beyond 127.0.0.1).
set -euo pipefail
cd "$(dirname "$0")/.."
exec .venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 60 \
  --limit-request-line 4094 --limit-request-fields 60 --access-logfile - --access-logformat '{"ts":"%(t)s","status":%(s)s,"method":"%(m)s","path":"%(U)s","dur_us":%(D)s}'
