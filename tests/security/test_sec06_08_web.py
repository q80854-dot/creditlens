import pytest

from apps.accounts.models import Role
from apps.analytics import engine as E
from apps.core.errors import AppError
from tests import factories as F

pytestmark = pytest.mark.sec


@pytest.fixture
def env(tmp_path):
    ws = F.workspace()
    ds = F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                   [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}, {"loan_key": F.lk(1), "snapshot_month_end": "2026-02-28"}])
    u = F.user(Role.ANALYST, ws)
    return ws, ds, u, F.logged_in(u, ws)


@pytest.mark.parametrize("name,params,code", [
    ("drop_table", {}, "UNKNOWN_TEMPLATE"),
    ("portfolio_monthly", {"product": "ALL' OR 1=1 --"}, "INVALID_PRODUCT"),
    ("portfolio_monthly", {"product": "ALL; DROP TABLE loan"}, "INVALID_PRODUCT"),
    ("portfolio_monthly", {"order_by": "1; select pg_sleep(10)"}, "UNKNOWN_PARAMETER"),
    ("group_event_rate", {"dimension": "gender"}, "SENSITIVE_DIMENSION_FORBIDDEN"),
    ("group_event_rate", {"dimension": "a.product) UNION SELECT customer_key FROM customer --"}, "INVALID_DIMENSION"),
    ("portfolio_monthly", {"as_of": "2030-01-31"}, "MONTH_OUT_OF_RANGE"),
    ("portfolio_monthly", {"as_of": "2026-01-31'::date; --"}, "INVALID_MONTH"),
    ("dbr_stress", {"income_shock": "99"}, "INVALID_SCENARIO"),
])
def test_SEC06_template_parameters_are_allowlisted(env, name, params, code):
    _, ds, _, _ = env
    with pytest.raises(AppError) as e:
        E.validate_params(F.ctx_for(ds), name, params)
    assert e.value.code == code


def test_SEC06_workbench_http_rejects_unknown_template_and_bad_values(env):
    *_, c = env
    assert c.post("/analytics/sql", {"template": "select * from customer"}).status_code == 404
    r = c.post("/analytics/sql", {"template": "portfolio_monthly", "product": "x' or '1'='1"})
    assert r.status_code == 400 and "x&#x27; or" not in r.content.decode()
    assert c.get("/api/v1/segments?dimension=religion").json()["code"] == "SENSITIVE_DIMENSION_FORBIDDEN"


def test_SEC06_statement_timeout_and_row_cap_enforced(env, monkeypatch):
    _, ds, _, _ = env
    monkeypatch.setattr(E, "load_sql", lambda name: "SELECT pg_sleep(7) WHERE %(dataset_id)s IS NOT NULL")
    with pytest.raises(AppError) as e:
        E.execute(F.ctx_for(ds), "portfolio_monthly", {})
    assert e.value.code == "QUERY_TIMEOUT"
    monkeypatch.setattr(E, "load_sql", lambda name: "SELECT g FROM generate_series(1, 2000) g WHERE %(dataset_id)s IS NOT NULL")
    with pytest.raises(AppError) as e:
        E.execute(F.ctx_for(ds), "portfolio_monthly", {})
    assert e.value.code == "RESULT_TOO_LARGE"


def test_SEC06_analytics_connection_is_read_only(env, monkeypatch):
    _, ds, _, _ = env
    from django.db import DatabaseError
    monkeypatch.setattr(E, "load_sql", lambda name: "SELECT 1; DELETE FROM analytics.v_dataset WHERE %(dataset_id)s IS NOT NULL")
    with pytest.raises((DatabaseError, AppError)):
        E.execute(F.ctx_for(ds), "portfolio_monthly", {})


def test_SEC07_user_text_is_escaped_and_csp_set(env):
    ws, ds, u, c = env
    payload = '<script>alert(1)</script><img src=x onerror=alert(2)>'
    r = c.post("/reports/create", {"report_type": "portfolio_monthly", "title": payload})
    assert r.status_code == 302
    page = c.get(r["Location"])
    html = page.content.decode()
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "onerror=alert" not in html.replace("onerror=alert(2)&gt;", "")
    csp = page["Content-Security-Policy"]
    for d in ["default-src 'self'", "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'", "form-action 'self'"]:
        assert d in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp


def test_SEC07_no_inline_scripts_or_styles_in_templates():
    import pathlib
    import re
    for p in pathlib.Path("templates").rglob("*.html"):
        t = p.read_text()
        assert not re.search(r"<script", t, re.I), p
        assert not re.search(r"\sstyle=", t, re.I), p
        assert "|safe" not in t and "autoescape off" not in t, p


def test_SEC08_csrf_and_origin_enforced(env):
    ws, ds, u, _ = env
    c = F.logged_in(u, ws, c=F.client(enforce_csrf_checks=True))
    assert c.post("/alerts/run").status_code == 403                          # no token
    c.get("/alerts")
    tok = c.cookies["csrftoken"].value
    r = c.post("/alerts/run", {"csrfmiddlewaretoken": tok}, HTTP_ORIGIN="https://evil.example", HTTP_HOST="127.0.0.1:8000")
    assert r.status_code == 403                                               # bad Origin
    r = c.post("/alerts/run", {"csrfmiddlewaretoken": tok}, HTTP_ORIGIN="http://127.0.0.1:8000", HTTP_HOST="127.0.0.1:8000")
    assert r.status_code == 302


def test_SEC08_no_cors_and_get_is_side_effect_free(env):
    *_, c = env
    r = c.get("/api/v1/portfolio", HTTP_ORIGIN="https://evil.example")
    assert "Access-Control-Allow-Origin" not in r
    assert c.get("/alerts/run").status_code == 405
    assert c.get("/logout").status_code in (401, 405)


def test_SEC08_disallowed_host_rejected():
    r = F.client().get("/login", HTTP_HOST="evil.example")
    assert r.status_code == 400
