# Semgrep triage (p/python, p/django, p/secrets; semgrep 1.187.0, --metrics off)

| Rule | Location | Verdict | Reason / evidence |
|---|---|---|---|
| open-redirect | apps/accounts/authz.py:141 (x2) | Not exploitable (false positive) | Redirect target is the fixed path `/reauth`; `next` is URL-quoted and re-validated by `_safe_next()` (must be same-site path, `url_has_allowed_host_and_scheme` with no external hosts). Regression test: `tests/security/test_sec_fuzz.py::test_open_redirect_next_is_rejected`. |
| insecure-file-permissions | scripts/backup_restore_test.py:72 | False positive | `os.chmod(dir, 0o700)` — owner-only, stricter than default. |
| insecure-file-permissions | scripts/init_secrets.py:23 | False positive | `os.chmod(secrets_dir, 0o700)` — owner-only. Secret files are created with `O_EXCL` mode 0600. |

| django-no-csrf-token | templates/datasets/map.html:25 | False positive | The form line itself contains `{% csrf_token %}`; the rule's pattern does not handle this long multi-line form. CSRF is additionally enforced globally by `CsrfViewMiddleware` (SEC08 tests: POST without token → 403). |

No Critical/High findings. Scanner output does not replace manual review or penetration testing.
