# syntax=docker/dockerfile:1
# Build stage downloads hash-pinned dependencies; runtime stage has no build tools and runs as non-root.
FROM python@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.lock .
# wheels are fetched on the host by `make wheels` (pip download --require-hashes); the build is offline and
# hash-verified again here, so no proxy CA or network credentials enter the image.
COPY wheelhouse/ /wheelhouse/
# Offline from a pre-downloaded wheelhouse when present (ADR-007), otherwise from PyPI. Hashes verified either way.
RUN python -m venv /opt/venv \
 && if ls /wheelhouse/*.whl >/dev/null 2>&1; then \
      /opt/venv/bin/pip install --no-index --find-links /wheelhouse --require-hashes --no-deps -r requirements.lock; \
    else /opt/venv/bin/pip install --require-hashes --no-deps -r requirements.lock; fi
COPY . .
# collectstatic needs importable settings: use throwaway build-only secrets that never reach the runtime image
# wheels were only needed for the venv above; keep them out of the runtime image
RUN find /app/wheelhouse -name '*.whl' -delete
RUN CREDITLENS_SECRETS_DIR=/tmp/build-secrets python scripts/init_secrets.py >/dev/null \
 && CREDITLENS_SECRETS_DIR=/tmp/build-secrets /opt/venv/bin/python manage.py collectstatic --noinput -v0 \
 && rm -rf /tmp/build-secrets

FROM python@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH \
    CREDITLENS_SECRETS_DIR=/run/secrets CREDITLENS_STAGING_DIR=/app/data/staging
# apply available Debian security fixes; remove libsqlite3 (unused: PostgreSQL only) to drop its unfixed CVEs
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
 && dpkg --purge --force-depends libsqlite3-0 \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb
RUN groupadd --system --gid 10001 creditlens && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin creditlens
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
# package managers are not needed at runtime (removes pip's vendored urllib3/msgpack/setuptools CVEs)
RUN rm -rf /usr/local/lib/python3.13/site-packages/pip /usr/local/lib/python3.13/site-packages/pip-* \
           /usr/local/lib/python3.13/site-packages/setuptools* /usr/local/bin/pip* \
           /opt/venv/lib/python3.13/site-packages/pip /opt/venv/lib/python3.13/site-packages/pip-* \
           /opt/venv/lib/python3.13/site-packages/setuptools* /opt/venv/bin/pip*
COPY --from=build --chown=root:root /app /app
# collectstatic honours FILE_UPLOAD_PERMISSIONS=0600; static assets must be world-readable but root-owned (immutable)
RUN chmod -R a+rX,go-w /app/staticfiles
RUN rm -rf /app/secrets /app/data && mkdir -p /app/data/staging && chown 10001:10001 /app/data/staging && chmod 0700 /app/data/staging
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/login',timeout=2).status==200 else 1)"
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--worker-tmp-dir", "/tmp", \
     "--limit-request-line", "4094", "--limit-request-fields", "60", "--access-logfile", "-"]
