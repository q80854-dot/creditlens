import pathlib
import re

import pytest
from django.conf import settings
from django.db import DatabaseError, connection, transaction

from apps.accounts.models import Role
from apps.audit import service as audit
from apps.audit.models import AuditEvent
from tests import factories as F

pytestmark = pytest.mark.sec


def test_SEC14_security_settings():
    assert settings.DEBUG is False
    assert settings.SESSION_COOKIE_HTTPONLY and settings.CSRF_COOKIE_HTTPONLY
    assert settings.SESSION_COOKIE_SAMESITE == "Strict"
    assert settings.SECURE_CONTENT_TYPE_NOSNIFF and settings.X_FRAME_OPTIONS == "DENY"
    assert "*" not in settings.ALLOWED_HOSTS and all(h in ("127.0.0.1", "localhost", "testserver") for h in settings.ALLOWED_HOSTS)
    assert "django.contrib.admin" not in settings.INSTALLED_APPS
    assert settings.PASSWORD_HASHERS[0].endswith("Argon2PasswordHasher")
    # loopback HTTP profile: Secure flag only with HTTPS profile (documented difference, not claimed as TLS)
    assert settings.SESSION_COOKIE_SECURE == settings.HTTPS_PROFILE


def test_SEC14_headers_and_no_store_on_pages_and_api(tmp_path):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    for path in ["/login", "/workspaces", "/api/v1/sql/templates", "/reports"]:
        r = c.get(path)
        assert r["Cache-Control"] == "no-store", path
        assert r["X-Content-Type-Options"] == "nosniff" and r["Referrer-Policy"] == "same-origin"
        assert "camera=()" in r["Permissions-Policy"] and r["X-Frame-Options"] == "DENY"
        assert re.fullmatch(r"[0-9a-f]{24}", r["X-Request-ID"])


def test_SEC14_errors_are_generic_json_without_internals():
    r = F.client().get("/api/v1/portfolio")
    body = r.json()
    assert set(body) == {"code", "message", "request_id"} and r.status_code == 401
    r = F.client().get("/no-such-page")
    assert r.status_code == 404 and "Traceback" not in r.content.decode()


def test_SEC14_no_secrets_in_repo_tracked_files():
    tracked = [p for p in pathlib.Path(".").rglob("*") if p.is_file() and not any(
        part in (".venv", ".git", "secrets", "staticfiles", "data", "node_modules") for part in p.parts)]
    pat = re.compile(r"(-----BEGIN (RSA|EC|OPENSSH) PRIVATE KEY|AKIA[0-9A-Z]{16}|ghp_[0-9A-Za-z]{36}|sk-[A-Za-z0-9]{32,})")
    hits = [str(p) for p in tracked if p.suffix in (".py", ".md", ".yml", ".yaml", ".toml", ".txt", ".sh", ".json", ".example", ".html")
            and pat.search(p.read_text(errors="ignore"))]
    assert not hits
    assert ".env.example" in {p.name for p in tracked}
    env = pathlib.Path(".env.example").read_text()
    assert "change-me" in env or "PLACEHOLDER" in env.upper()


@pytest.mark.parametrize("sql", ["UPDATE audit_event SET action = 'x'", "DELETE FROM audit_event", "TRUNCATE audit_event"])
def test_SEC16_app_role_cannot_modify_audit(sql):
    audit.record("test.event")
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(sql)


def test_SEC16_control_characters_are_encoded():
    ev = audit.record("test.inject\r\nFAKE-LINE", reason_code="X\nY", meta={"note": "a\r\nforged: line", "password": "nope"})
    assert "\n" not in ev.action and "\r" not in ev.reason_code
    assert "\n" not in ev.meta["note"] and "\\u000a" in ev.meta["note"]
    assert "password" not in ev.meta                                      # forbidden keys dropped


def test_SEC17_hash_chain_detects_tampering_by_superuser():
    import subprocess
    audit.record("test.chain")
    assert audit.verify_chain()["ok"]
    ev = audit.record("test.victim", meta={"n": 1})
    def superuser(sql):  # test-only: a DB superuser bypassing the append-only trigger
        subprocess.run(["su", "-s", "/bin/bash", "postgres", "-c",  # nosec
                        f"/usr/lib/postgresql/16/bin/psql -h {settings.DB_HOST} -d {settings.DATABASES['default']['NAME']} -X -q -v ON_ERROR_STOP=1"],
                       input=sql, text=True, check=True)
    tamper = "ALTER TABLE audit_event DISABLE TRIGGER audit_event_append_only; UPDATE audit_event SET meta = '{{\"n\": {v}}}' WHERE id = {i}; ALTER TABLE audit_event ENABLE TRIGGER audit_event_append_only;"
    superuser(tamper.format(v=999, i=int(ev.id)))
    res = audit.verify_chain()
    assert res["ok"] is False and res["broken_at"] == ev.id
    superuser(tamper.format(v=1, i=int(ev.id)))  # restore so later checks see a valid chain
    assert audit.verify_chain()["ok"]


def test_SEC17_sensitive_actions_fail_closed_when_audit_unavailable(tmp_path, monkeypatch):
    ws = F.workspace()
    F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
              [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}])
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    from apps.reports.models import Report

    def boom(*a, **k):
        raise audit.AuditWriteError("down")
    monkeypatch.setattr("apps.reports.views.audit.record", boom)
    r = c.post("/reports/create", {"report_type": "portfolio_monthly", "title": "should-not-exist"})
    assert r.status_code == 503
    from apps.core.db import workspace_context
    with workspace_context(ws.pk):
        assert not Report.objects.filter(title="should-not-exist").exists()   # rolled back with the failed audit


def test_SEC18_read_rate_limit_returns_429_with_retry_after(tmp_path, settings):
    settings.RATE_LIMITS = {**settings.RATE_LIMITS, "read": (5, 60)}
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    codes = [c.get("/api/v1/sql/templates").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    r = c.get("/api/v1/sql/templates")
    assert int(r["Retry-After"]) >= 1 and r.json()["code"] == "RATE_LIMIT_READ"


def test_SEC20_database_has_no_tcp_listener():
    with connection.cursor() as cur:
        cur.execute("SHOW listen_addresses")
        assert cur.fetchone()[0] == ""


def test_SEC20_no_outbound_http_or_url_fetch_in_application_code():
    banned = re.compile(r"\b(import requests|from requests|urllib\.request|http\.client|httpx|aiohttp|socket\.create_connection|openai|anthropic)\b")
    offenders = [str(p) for p in pathlib.Path("apps").rglob("*.py") if banned.search(p.read_text())]
    assert not offenders
    assert settings.EXTERNAL_AI_ENABLED is False


def test_SEC20_run_script_and_compose_bind_loopback_only():
    assert "--bind 127.0.0.1:8000" in pathlib.Path("scripts/run_server.sh").read_text()
    compose = pathlib.Path("compose.yaml").read_text()
    assert '"127.0.0.1:8000:8000"' in compose
    db_block = compose.split("db:")[1].split("app:")[0] if compose.index("db:") < compose.index("app:") else compose.split("db:")[1]
    assert "ports:" not in db_block


def test_SEC21_synthetic_events_raise_security_alerts_visible_in_center():
    from apps.security.detect import run_detection
    from apps.security.models import SecurityAlert
    u = F.user()
    c = F.client()
    for _ in range(5):
        c.post("/login", {"username": u.username, "password": "wrong-password-xxxxxxxx"})
    ws = F.workspace()
    intruder = F.user(Role.ANALYST, F.workspace())
    ic = F.logged_in(intruder, ws)              # session pointing at a workspace the user is not a member of
    for _ in range(5):
        ic.get("/api/v1/portfolio")
    created, chain = run_detection()
    kinds = set(SecurityAlert.objects.values_list("kind", flat=True))
    assert {"LOGIN_FAILURE_BURST", "CROSS_WORKSPACE_DENIES"} <= kinds and chain["ok"]
    auditor = F.user(Role.SECURITY_AUDITOR, ws)
    page = F.logged_in(auditor, ws).get("/security").content.decode()
    assert "LOGIN_FAILURE_BURST" in page and "CROSS_WORKSPACE_DENIES" in page


def test_SEC08_static_assets_have_no_wildcard_cors():
    from django.contrib.staticfiles.storage import staticfiles_storage
    r = F.client().get("/static/" + staticfiles_storage.stored_name("css/app.css"))
    assert r.status_code == 200
    assert "Access-Control-Allow-Origin" not in r and r["X-Content-Type-Options"] == "nosniff"
