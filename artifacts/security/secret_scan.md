# Secret scan (detect-secrets 1.5.0, all tracked + untracked non-ignored files; secrets/ is git-ignored)

7 candidates, all reviewed — none is a usable secret:

| File:line | Detector | Verdict |
|---|---|---|
| scripts/dev_db.sh:24 | Secret Keyword | PostgreSQL setting name `password_encryption = 'scram-sha-256'` |
| scripts/dev_db.sh:38 | Secret Keyword | secret *file names* (`db_ro_password`), values read at runtime from ./secrets |
| scripts/docker_secrets.sh:9,12 | Secret Keyword | loop over secret *file names*; no values |
| tests/factories.py:17 | Secret Keyword | test-only password for ephemeral users in the isolated test DB |
| tests/security/test_sec09_13_data.py:162 | Hex High Entropy | fake national-ID pattern used to test PII rejection |
| tests/security/test_sec14_21_ops.py:149 | Secret Keyword | deliberately wrong password used in brute-force test |

Real secrets are generated per environment by `scripts/init_secrets.py` into `secrets/` (0600, git-ignored) and never printed.
Git history contains only these same files (repo created in this session). Leaked secrets would require rotation, not just deletion.
