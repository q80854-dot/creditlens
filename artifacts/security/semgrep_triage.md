# Semgrep triage (p/python, p/django, p/secrets; semgrep 1.187.0, --metrics off)

| Rule | Location | Verdict | Reason / evidence |
|---|---|---|---|
| insecure-file-permissions | scripts/backup_restore_test.py:73 | False positive | `os.chmod(dir, 0o700)` (rule reports the following line) — owner-only, stricter than default. |
| insecure-file-permissions | scripts/init_secrets.py:23 | False positive | `os.chmod(secrets_dir, 0o700)` — owner-only. Secret files are created with `O_EXCL` mode 0600. |

2026-11-29 rerun: 2 WARNING, 0 ERROR (both owner-only `chmod 0o700`, false positives). No Critical/High findings. Scanner output does not replace manual review or penetration testing.
