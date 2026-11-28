# CreditLens — reproducible local commands (Linux dev container / CI).
# Laptop users: see README「在你自己的電腦上啟動（Docker）」.
PY := .venv/bin/python
.PHONY: setup secrets db migrate seed creds run test scale security backup-test container-check wheels docker-up docker-seed docker-creds docker-down research e2e evidence

setup:            ## venv + hash-verified dependencies + secrets + local DB + migrations
	python3 -m venv .venv
	.venv/bin/pip install --require-hashes -r requirements.lock
	.venv/bin/pip install --require-hashes -r requirements-dev.lock
	$(MAKE) secrets db migrate
	$(PY) manage.py collectstatic --noinput -v0

secrets:          ## random local secrets in ./secrets (0600), never printed
	python3 scripts/init_secrets.py

db:               ## PostgreSQL 16 on a unix socket only (no TCP listener)
	bash scripts/dev_db.sh init

migrate:
	CREDITLENS_DB_ROLE=migrate $(PY) manage.py migrate

seed:             ## synthetic demo data (seed=42) + demo accounts -> secrets/demo_credentials.json
	$(PY) manage.py seed_demo

creds:            ## show demo accounts in YOUR terminal (with current TOTP codes)
	$(PY) scripts/show_demo_credentials.py

run:              ## loopback only: http://127.0.0.1:8000
	bash scripts/run_server.sh

test:             ## fresh test DB + full pytest suite with coverage + JUnit
	bash scripts/test_db_reset.sh
	$(PY) -m coverage run -m pytest tests --junitxml=artifacts/test-results/junit.xml
	$(PY) -m coverage report | tee artifacts/test-results/coverage.txt

scale:            ## 50,000-customer accuracy + latency run (test DB)
	$(PY) scripts/accuracy_at_scale.py

security:         ## SCA + SAST + SBOM (container scan and DAST: see docs/STATUS.md)
	.venv/bin/pip-audit -r requirements.lock --require-hashes --disable-pip -f json -o artifacts/security/pip-audit.json
	.venv/bin/bandit -q -r apps config scripts -f json -o artifacts/security/bandit.json
	.venv/bin/cyclonedx-py requirements requirements.lock --of JSON -o artifacts/security/sbom-python.cdx.json

backup-test:      ## backup -> checksum -> restore into isolated DB -> verify
	$(PY) scripts/backup_restore_test.py

container-check:  ## requires the compose stack running
	bash scripts/container_check.sh

wheels:           ## optional: pre-download hash-pinned wheels for an offline image build
	.venv/bin/pip download --require-hashes --no-deps --only-binary=:all: -r requirements.lock -d wheelhouse

docker-up:
	docker compose build
	docker compose run --rm init
	docker compose up -d

docker-seed:
	docker compose run --rm seed

docker-creds:
	docker compose run --rm creds

docker-down:      ## stop containers, keep data
	docker compose down

research:         ## P1 offline UCI benchmark (separate venv, hashed lock)
	python3 -m venv .venv-research
	.venv-research/bin/pip install --require-hashes -r requirements-research.lock
	.venv-research/bin/python -I research/uci_default/run.py data/raw/uci/uci_350.zip

e2e:              ## Playwright browser E2E against a loopback server on :8001 (test DB)
	$(PY) scripts/e2e_prepare.py /tmp/creditlens-e2e && node tests/e2e/flow.spec.mjs /tmp/creditlens-e2e/e2e.json

evidence:         ## derive SEC01-SEC25 status from artifacts and record into the security center
	$(PY) scripts/record_all_evidence.py
