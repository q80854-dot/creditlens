# Semgrep triage (p/python, p/django, p/secrets; semgrep 1.187.0, --metrics off)

| Rule | Location | Verdict | Reason / evidence |
|---|---|---|---|
| insecure-file-permissions | scripts/backup_restore_test.py:73 | False positive | `os.chmod(dir, 0o700)` (rule reports the following line) — owner-only, stricter than default. |
| insecure-file-permissions | scripts/init_secrets.py:23 | False positive | `os.chmod(secrets_dir, 0o700)` — owner-only. Secret files are created with `O_EXCL` mode 0600. |
| django-no-csrf-token | templates/datasets/map.html:28 | False positive | The form line itself contains `{% csrf_token %}`; the rule's pattern does not handle this long multi-line form. CSRF is additionally enforced globally by `CsrfViewMiddleware` (SEC08 tests: POST without token → 403). |

2026-11-28 rerun: 3 WARNING, 0 ERROR (the earlier open-redirect warnings disappeared after the admin reauth redirect was changed to the fixed path `/reauth?next=/admin/accounts`). No Critical/High findings. Scanner output does not replace manual review or penetration testing.
