# Secret scan (detect-secrets 1.5.0, 2026-11-29; all tracked + untracked non-ignored files except binary/CSV/lock files; secrets/ is git-ignored)

16 candidates, all reviewed — none is a usable secret:

| File:line | Detector | Verdict |
|---|---|---|
| Makefile:14 | Secret Keyword | command `python3 scripts/init_secrets.py` (script name, no value) |
| research/results/uci_logreg.json:8, uci_roll.json:5, research/uci_default/run.py:29 | Hex High Entropy | SHA-256 checksum of the public UCI dataset ZIP (integrity pin) |
| scripts/dev_db.sh:24 | Secret Keyword | PostgreSQL setting name `password_encryption = 'scram-sha-256'` |
| scripts/dev_db.sh:38 | Secret Keyword | secret *file names* (`db_ro_password`); values read at runtime from ./secrets |
| tests/e2e/flow.spec.mjs:19 | Base64 High Entropy | the RFC 4648 Base32 alphabet used to compute TOTP in the E2E test |
| tests/integration/test_field_mapping.py:127, tests/security/test_review_fixes.py:40 (×2), tests/security/test_sec09_13_data.py:162 | Hex High Entropy | fake national-ID / phone patterns used to test PII rejection |
| tests/factories.py:17 | Secret Keyword | test-only password for ephemeral users in the isolated test DB |
| tests/security/test_review_fixes.py:79, test_sec14_21_ops.py:148, test_sec_fuzz.py:252,260 | Secret Keyword | deliberately wrong / guessable passwords used in throttle and password-change tests |

Real secrets are generated per environment by `scripts/init_secrets.py` into `secrets/` (0600, git-ignored) and never printed.
Leaked secrets would require rotation, not just deletion.
