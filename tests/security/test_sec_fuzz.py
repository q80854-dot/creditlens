"""Large-volume adversarial / fuzz tests (deterministic seeds so any failure is reproducible)."""
import io
import random
import uuid

import pytest
from django.urls import URLPattern, get_resolver

from apps.accounts.models import Role
from apps.analytics import engine as E
from apps.core.csvsafe import safe_cell
from apps.core.errors import AppError
from apps.datasets import importer
from apps.datasets.schemas import SCHEMAS, header
from tests import factories as F

pytestmark = pytest.mark.sec

PAYLOADS = [
    "' OR '1'='1", "1; DROP TABLE loan; --", "\" OR \"\"=\"", "' UNION SELECT customer_key, 1 FROM customer --", "%' AND 1=1 --",
    "1)) OR pg_sleep(10)--", "$$; COPY customer TO '/tmp/x'; $$", "\\x00", "\x00", "<script>alert(1)</script>", "\"><svg onload=alert(1)>",
    "javascript:alert(1)", "{{7*7}}", "${7*7}", "{% debug %}", "../../../../etc/passwd", "..%2f..%2fetc%2fpasswd", "%00", "\r\nSet-Cookie: x=1",
    "=HYPERLINK(\"http://evil\")", "+cmd|' /C calc'!A0", "@SUM(1+1)", "-2+3", "＝1+1", "‮gnp.csv", "A" * 5000, "𝕊𝕐ℕ", "١٢٣", "NaN",
    "Infinity", "-0", "1e309", "0x41", "SYN-C000001'--", "SYN-C0000001", "ALL\n", "ALL ", "all", "PERSONAL_LOAN;", "gender", "religion",
    "2026-02-30", "2026-13-31", "9999-12-31", "0000-01-01", "2026-01-31T00:00:00", "-1", "999999999999999999999", "None", "null", "[]", "{}",
]


def _mutate(rnd, text):
    ops = [
        lambda t: t.replace(",", ";", 1),
        lambda t: t + rnd.choice(PAYLOADS) + "\n",
        lambda t: t.replace("\n", "\r", 1),
        lambda t: t[: rnd.randint(0, len(t))],
        lambda t: t.replace(rnd.choice(t.split(",") or ["x"]), rnd.choice(PAYLOADS), 1),
        lambda t: t + ",extra",
        lambda t: '"' + t,
        lambda t: t.replace("\n", "\n\n"),
        lambda t: "﻿﻿" + t,
        lambda t: t.upper(),
    ]
    for _ in range(rnd.randint(1, 3)):
        text = rnd.choice(ops)(text)
    return text


VALID_ROWS = {
    "customers": "SYN-C000001,50000.00,2025-12-31,1000.00,100.00\n",
    "loans": "SYN-L000001,SYN-C000001,PERSONAL_LOAN,2025-12-15,100000.00,0.05,FIXED,36,,,TWD\n",
    "monthly_snapshots": "SYN-L000001,2026-01-31,100.00,30,0.05,10.00,10.00,0,OPEN,,\n",
    "customer_monthly_snapshots": "SYN-C000001,2026-01-31,50000.00,0.00,0.00,,\n",
}


@pytest.mark.parametrize("kind", list(SCHEMAS))
def test_fuzz_csv_parser_never_crashes_or_echoes(kind):
    rnd = random.Random(f"csv-{kind}")
    base = ",".join(header(kind)) + "\n" + VALID_ROWS[kind]  # one row: duplicate keys would always be rejected
    accepted = rejected = 0
    for _ in range(1500):
        text = _mutate(rnd, base)
        raw = text.encode("utf-8", "surrogatepass") if rnd.random() < 0.9 else bytes(rnd.getrandbits(8) for _ in range(rnd.randint(1, 300)))
        try:
            rows, sha, n = importer.parse_file(kind, io.BytesIO(raw), len(raw))
            accepted += 1
            assert n == len(rows) and len(sha) == 64
            for r in rows:   # anything accepted is fully typed: no raw strings except keys/enums
                assert all(v is None or not isinstance(v, str) or v.isascii() and "=" not in v and "<" not in v for v in r)
        except importer.ImportRejected as e:
            rejected += 1
            blob = repr(e.errors)
            for p in PAYLOADS:
                if len(p) > 3 and p not in ("None", "null", "NaN", "-0") and not p.isdigit():
                    assert p not in blob
    assert rejected > 1000
    good = base.encode()
    rows, _, n = importer.parse_file(kind, io.BytesIO(good), len(good))   # the untouched valid sample is accepted
    assert n == 1


@pytest.fixture(scope="module")
def fuzz_env(django_db_blocker, tmp_path_factory):
    with django_db_blocker.unblock():
        ws = F.workspace()
        ds = F.publish(ws, tmp_path_factory.mktemp("fz"), [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                       [{"loan_key": F.lk(1), "snapshot_month_end": m} for m in ("2026-01-31", "2026-02-28", "2026-03-31")])
        return ws, ds


def test_fuzz_template_parameters(fuzz_env):
    _, ds = fuzz_env
    ctx = F.ctx_for(ds)
    rnd = random.Random("params")
    keys = ["as_of", "obs_month", "product", "dimension", "income_shock", "rate_shock", "order_by", "limit", "sql", "dataset_id"]
    ok = bad = 0
    for _ in range(3000):
        name = rnd.choice(list(E.TEMPLATES) + ["x", "../portfolio_monthly", "portfolio_monthly;"])
        params = {rnd.choice(keys): rnd.choice(PAYLOADS + ["ALL", "2026-02-28", "20", "product", "PERSONAL_LOAN"]) for _ in range(rnd.randint(0, 3))}
        try:
            E.validate_params(ctx, name, params)
            ok += 1
        except AppError as e:
            bad += 1
            assert e.status in (400, 404)
    assert bad > 2000 and ok > 0


def test_fuzz_template_execution_never_errors_at_db_level(fuzz_env):
    """Valid-but-unusual combinations of allowlisted values must always execute cleanly."""
    _, ds = fuzz_env
    ctx = F.ctx_for(ds)
    combos = 0
    for name, t in E.TEMPLATES.items():
        for product in E.PRODUCTS:
            for m in ctx.months[:-1]:
                raw = {k: v for k, v in {"as_of": m, "obs_month": m, "product": product, "dimension": "history_band",
                                         "income_shock": "30", "rate_shock": "200"}.items() if k in t.params}
                E.execute(ctx, name, raw)
                combos += 1
    assert combos >= 60


def _routes():
    for p in get_resolver().url_patterns:
        if isinstance(p, URLPattern):
            yield str(p.pattern), p.name


def _url(route, ids):
    return "/" + route.replace("<uuid:user_id>", ids["user"]).replace("<uuid:job_id>", ids["job"]).replace("<uuid:alert_id>", ids["alert"]) \
        .replace("<uuid:report_id>", ids["report"]).replace("<int:alert_id>", "1").replace("<str:kind>", "customers")


@pytest.fixture(scope="module")
def victim(django_db_blocker, tmp_path_factory):
    """Workspace A with real objects; attacker is a member of workspace B only."""
    with django_db_blocker.unblock():
        from apps.alerts.models import Alert
        from apps.core.db import workspace_context
        from apps.datasets.models import ImportJob
        from apps.reports.service import build
        a, b = F.workspace(), F.workspace()
        ds = F.publish(a, tmp_path_factory.mktemp("v"), [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                       [{"loan_key": F.lk(1), "snapshot_month_end": m} for m in ("2026-01-31", "2026-02-28")])
        owner = F.user(Role.RISK_REVIEWER, a)
        with workspace_context(a.pk):
            rep = build(F.ctx_for(ds), "portfolio_monthly", {}, owner, "secret-report")
            rep.status = "APPROVED"
            rep.save(update_fields=["status"])
            al = Alert.objects.create(workspace=a, dataset=ds, metric_run=rep.metric_run, rule_id="A1", group_key="g", rule_version="v",
                                      observation_month="2026-02-28", severity="LOW", evidence_json={"n": 1})
            job = ImportJob.objects.create(workspace=a, name="j", actor_id="x", declared_synthetic=True)
        ids = {"user": str(owner.pk), "job": str(job.pk), "alert": str(al.pk), "report": str(rep.pk)}
        attackers = {r: F.user(r, b) for r in (Role.ANALYST, Role.RISK_REVIEWER, Role.SECURITY_AUDITOR)}
        return a, b, ids, attackers


def test_idor_sweep_all_object_routes_all_roles_all_methods(victim):
    a, b, ids, attackers = victim
    leaks = []
    for role, u in attackers.items():
        c = F.logged_in(u, b)
        F.reauth(c)
        for route, name in _routes():
            if "<" not in route or name == "schema_template":  # header-only public template, not workspace data
                continue
            url = _url(route, ids)
            for method in ("get", "post", "put", "patch", "delete"):
                r = getattr(c, method)(url, {"reason": "attempted access", "status": "INVESTIGATING", "kind": "customers",
                                             "workspace": str(a.pk), "role": "ANALYST", "active": "0"})
                body = r.content.decode(errors="ignore")
                if r.status_code == 200 or "secret-report" in body:
                    leaks.append((role, method, url, r.status_code))
                assert r.status_code < 500, (role, method, url, r.status_code)
    assert not leaks, leaks


def test_unsafe_methods_never_succeed_on_any_route(victim):
    _, b, ids, attackers = victim
    c = F.logged_in(attackers[Role.ANALYST], b)
    for route, _ in _routes():
        url = _url(route, ids)
        for method in ("put", "patch", "delete", "options", "trace"):
            r = c.generic(method.upper(), url)
            assert r.status_code in (302, 400, 401, 403, 404, 405), (method, url, r.status_code)


def test_fuzz_query_strings_on_every_get_route(fuzz_env):
    ws, ds = fuzz_env
    users = [F.user(Role.ANALYST, ws), F.user(Role.RISK_REVIEWER, ws), F.user(Role.SECURITY_AUDITOR, ws)]
    rnd = random.Random("qs")
    keys = ["product", "as_of", "obs_month", "dimension", "income_shock", "rate_shock", "mode", "measure", "status", "page", "action",
            "decision", "next", "template"]
    from django.conf import settings
    settings.RATE_LIMITS = {**settings.RATE_LIMITS, "read": (100000, 60)}
    n = 0
    for u in users:
        c = F.logged_in(u, ws)
        for route, name in _routes():
            if "<" in route or name in ("logout",):
                continue
            for _ in range(25):
                q = {rnd.choice(keys): rnd.choice(PAYLOADS) for _ in range(rnd.randint(1, 3))}
                r = c.get("/" + route, q)
                n += 1
                assert r.status_code in (200, 302, 400, 401, 403, 404, 405), ("/" + route, q, r.status_code)
                body = r.content.decode(errors="ignore")
                assert "<script>alert(1)</script>" not in body and "<svg onload" not in body
                assert "Traceback" not in body and "psycopg" not in body and "SELECT " not in body.split("<pre>")[0][-200:] or name == "sql"
    assert n > 1000


def test_open_redirect_next_is_rejected():
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    for evil in ["//evil.example", "https://evil.example/x", "/\\evil.example", "\\\\evil.example", "javascript:alert(1)", "http:/evil"]:
        c = F.logged_in(u, ws)
        r = c.post("/reauth?next=" + evil, {"password": F.PASSWORD})
        assert r.status_code == 302 and r["Location"] == "/workspaces", (evil, r["Location"])


def test_extreme_dates_rejected_not_crash():
    for v in ["9999-12-31", "0001-01-31", "2101-01-31", "1899-12-31"]:
        body = ",".join(header("customer_monthly_snapshots")) + f"\nSYN-C000001,{v},1.00,,,,\n"
        with pytest.raises(importer.ImportRejected) as e:
            importer.parse_file("customer_monthly_snapshots", io.BytesIO(body.encode()), len(body))
        assert e.value.errors[0]["code"] in ("DATE_OUT_OF_RANGE", "INVALID_DATE")


def test_template_kind_path_traversal_and_unknown():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    for kind in ["..%2f..%2fetc%2fpasswd", "../settings", "customers%00", "CUSTOMERS", "x" * 300]:
        assert c.get(f"/datasets/template/{kind}.csv").status_code == 404


def test_oversized_and_overfielded_form_bodies_rejected():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws, c=F.client(enforce_csrf_checks=True))
    from apps.analytics.models import MetricRun
    before = MetricRun.objects.count()
    r = c.post("/alerts/run", {"x": "A" * 200_000})          # RequestDataTooBig while CSRF middleware parses the body
    assert r.status_code in (400, 403)
    r = c.post("/alerts/run", {f"f{i}": "1" for i in range(500)})   # TooManyFieldsSent
    assert r.status_code in (400, 403)
    assert MetricRun.objects.count() == before                       # nothing executed


def test_x_forwarded_for_spoofing_does_not_bypass_login_throttle():
    u = F.user()
    for i in range(5):
        F.client(ip="10.250.0.1").post("/login", {"username": u.username, "password": "bad-password-xxxxxxx"}, HTTP_X_FORWARDED_FOR=f"1.2.3.{i}")
    r = F.client(ip="10.250.0.1").post("/login", {"username": u.username, "password": F.PASSWORD}, HTTP_X_FORWARDED_FOR="9.9.9.9")
    assert r.status_code == 429


def test_password_spraying_many_accounts_trips_source_limit():
    users = [F.user() for _ in range(22)]
    c = F.client(ip="10.251.0.1")
    codes = [c.post("/login", {"username": u.username, "password": "Spring2026!Spring2026"}).status_code for u in users]
    assert 429 in codes[20:] or codes.count(429) >= 1


def test_safe_cell_fuzz():
    rnd = random.Random("cells")
    alphabet = "=+-@\t\r\n|%  　＝＋－＠abc123,\"'"
    for _ in range(5000):
        s = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 8)))
        out = safe_cell(s)
        visible = out.lstrip()
        if not out.startswith("'"):
            first = s.strip("  　")
            assert not first or first[0] not in "=+-@\t\r\n|%＝＋－＠", repr(s)
        assert visible


def test_uuid_route_garbage_is_404_not_500():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.RISK_REVIEWER, ws), ws)
    for bad in ["not-a-uuid", "1' or '1'='1", str(uuid.uuid4()) + "x", "%00"]:
        assert c.get(f"/reports/{bad}").status_code == 404
