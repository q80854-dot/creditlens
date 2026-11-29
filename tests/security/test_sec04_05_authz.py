"""SEC04 route matrix (deny-by-default) and SEC05 workspace isolation / RLS."""
import uuid

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.urls import URLPattern, URLResolver, get_resolver

from apps.accounts.models import Role
from apps.core.db import workspace_context
from apps.datasets.models import Customer, Dataset
from tests import factories as F

pytestmark = pytest.mark.sec
PUBLIC = {"root", "login", "login_mfa", "logout"}


def _patterns(res=None, prefix=""):
    res = res or get_resolver()
    for p in res.url_patterns:
        if isinstance(p, URLResolver):
            yield from _patterns(p, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p


def _concrete(route):
    return "/" + route.replace("<uuid:user_id>", str(uuid.uuid4())).replace("<uuid:job_id>", str(uuid.uuid4())) \
        .replace("<uuid:alert_id>", str(uuid.uuid4())).replace("<uuid:report_id>", str(uuid.uuid4())) \
        .replace("<int:alert_id>", "999999").replace("<str:kind>", "customers")


def test_SEC04_every_route_declares_authorization():
    missing = []
    for route, p in _patterns():
        cb = p.callback
        authz = getattr(cb, "authz", None) or getattr(getattr(cb, "view_class", None), "authz", None) or getattr(cb, "__wrapped__", None) and getattr(cb.__wrapped__, "authz", None)
        if authz is None and p.name not in PUBLIC:
            missing.append(route)
    assert not missing, f"routes without authz decorator: {missing}"


def test_SEC04_anonymous_denied_everywhere_except_public():
    c = F.client()
    leaks = []
    for route, p in _patterns():
        if p.name in PUBLIC:
            continue
        url = _concrete(route)
        for method in ("get", "post"):
            r = getattr(c, method)(url)
            if r.status_code == 200 or (r.status_code == 302 and not r["Location"].startswith(("/login", "/reauth"))):
                leaks.append((method, url, r.status_code))
    assert not leaks, leaks


ROLE_MATRIX = {
    # path: allowed roles (others must be denied)
    "/portfolio": {"ANALYST", "RISK_REVIEWER"},
    "/summary": {"ANALYST", "RISK_REVIEWER"},
    "/methodology": {"ANALYST", "RISK_REVIEWER"},
    "/datasets": {"ANALYST", "RISK_REVIEWER"},
    "/analytics/segments": {"ANALYST", "RISK_REVIEWER"},
    "/analytics/vintage": {"ANALYST", "RISK_REVIEWER"},
    "/analytics/roll-rate": {"ANALYST", "RISK_REVIEWER"},
    "/analytics/stress": {"ANALYST", "RISK_REVIEWER"},
    "/analytics/sql": {"ANALYST", "RISK_REVIEWER"},
    "/alerts": {"ANALYST", "RISK_REVIEWER"},
    "/reports": {"ANALYST", "RISK_REVIEWER"},
    "/api/v1/portfolio": {"ANALYST", "RISK_REVIEWER"},
    "/api/v1/alerts": {"ANALYST", "RISK_REVIEWER"},
    "/security": {"SECURITY_AUDITOR", "SYSTEM_ADMIN"},
    "/security/audit": {"SECURITY_AUDITOR"},
    "/api/v1/security/evidence": {"SECURITY_AUDITOR", "SYSTEM_ADMIN"},
    "/admin/accounts": {"SYSTEM_ADMIN"},
}


@pytest.fixture(scope="module")
def role_clients(django_db_blocker, tmp_path_factory):
    with django_db_blocker.unblock():
        ws = F.workspace()
        F.publish(ws, tmp_path_factory.mktemp("rm"), [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                  [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}, {"loan_key": F.lk(1), "snapshot_month_end": "2026-02-28"}])
        users = {r: F.user(r, ws) for r in ("ANALYST", "RISK_REVIEWER", "SECURITY_AUDITOR")}
        users["SYSTEM_ADMIN"] = F.user(admin=True)
        return {r: F.logged_in(u, ws if r != "SYSTEM_ADMIN" else None) for r, u in users.items()}


@pytest.mark.parametrize("path", list(ROLE_MATRIX))
def test_SEC04_role_matrix(role_clients, path):
    for role, c in role_clients.items():
        r = c.get(path)
        if role in ROLE_MATRIX[path]:
            assert r.status_code == 200, (role, path, r.status_code)
        else:
            assert r.status_code in (302, 401, 403), (role, path, r.status_code)
            assert r.status_code != 200


def test_SEC04_role_specific_writes():
    ws = F.workspace()
    analyst, reviewer = F.user(Role.ANALYST, ws), F.user(Role.RISK_REVIEWER, ws)
    rc = F.logged_in(reviewer, ws)
    assert rc.post("/datasets/imports", {"name": "x", "declare_synthetic": "yes"}).status_code == 403   # reviewer cannot import
    ac = F.logged_in(analyst, ws)
    assert ac.post(f"/alerts/{uuid.uuid4()}/transition", {"status": "INVESTIGATING", "reason": "xxxxx"}).status_code == 403


@pytest.fixture
def two_workspaces(tmp_path):
    a, b = F.workspace(), F.workspace()
    ds_a = F.publish(a, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                     [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}])
    return a, b, ds_a


def test_SEC05_cross_workspace_ids_return_404(two_workspaces, tmp_path):
    a, b, ds_a = two_workspaces
    from apps.reports.service import build
    ua, ub = F.user(Role.RISK_REVIEWER, a), F.user(Role.RISK_REVIEWER, b)
    with workspace_context(a.pk):
        rep = build(F.ctx_for(ds_a), "portfolio_monthly", {}, ua, "a-report")
        from apps.alerts.models import Alert
        alert = Alert.objects.create(workspace=a, dataset=ds_a, metric_run=rep.metric_run, rule_id="A1", group_key="g",
                                     rule_version="v", observation_month="2026-01-31", severity="LOW", evidence_json={"n": 1})
        from apps.datasets.models import ImportJob
        job = ImportJob.objects.create(workspace=a, name="j", actor_id="x")
    cb = F.logged_in(ub, b)
    F.reauth(cb)
    for path in [f"/reports/{rep.pk}", f"/alerts/{alert.pk}", f"/datasets/imports/{job.pk}"]:
        assert cb.get(path).status_code == 404
    assert cb.post(f"/reports/{rep.pk}/download", {"reason": "steal it"}).status_code == 404
    assert cb.post(f"/reports/{rep.pk}/approve").status_code == 404
    assert cb.post("/datasets/select", {"dataset_id": str(ds_a.pk)}).status_code == 404
    # forging another workspace into the session is refused (membership re-checked every request)
    s = cb.session
    s["workspace_id"] = str(a.pk)
    s.save()
    assert cb.get("/portfolio").status_code == 302 and cb.get("/api/v1/portfolio").status_code == 403


def test_SEC05_rls_denies_without_context_and_isolates(two_workspaces):
    a, b, ds_a = two_workspaces
    assert Dataset.objects.filter(pk=ds_a.pk).count() == 0                 # no context => no rows
    with workspace_context(b.pk):
        assert Dataset.objects.filter(pk=ds_a.pk).count() == 0             # other workspace => no rows
        assert Customer.objects.filter(dataset_id=ds_a.pk).count() == 0
    with workspace_context(a.pk):
        assert Dataset.objects.filter(pk=ds_a.pk).count() == 1
    assert Dataset.objects.filter(pk=ds_a.pk).count() == 0                 # context does not leak after txn


def test_SEC05_rls_with_check_blocks_cross_workspace_insert(two_workspaces):
    a, b, ds_a = two_workspaces
    with pytest.raises(DatabaseError):
        with workspace_context(b.pk):
            with connection.cursor() as cur:
                cur.execute("INSERT INTO import_job (id, workspace_id, name, status, schema_version, safe_error_codes, received_rows, "
                            "accepted_rows, rejected_rows, input_hash, file_hashes, file_rows, file_bytes, declared_synthetic, actor_id, started_at) "
                            "VALUES (gen_random_uuid(), %s, 'x', 'STAGING', 'v1', '[]', 0,0,0,'','{}','{}','{}', true, 'x', now())", [a.pk])


def test_SEC05_readonly_analytics_role_cannot_touch_base_tables_or_write(two_workspaces):
    a, _, ds_a = two_workspaces
    for sql in ["SELECT count(*) FROM customer", "SELECT count(*) FROM audit_event", "SELECT count(*) FROM account_user",
                "INSERT INTO analytics.v_dataset (id) VALUES (gen_random_uuid())", "CREATE TABLE x (i int)"]:
        with pytest.raises(DatabaseError):
            with transaction.atomic(using="analytics"):
                with connections["analytics"].cursor() as cur:
                    cur.execute(sql)
    with transaction.atomic(using="analytics"):
        with connections["analytics"].cursor() as cur:
            cur.execute("SELECT count(*) FROM analytics.v_dataset")
            assert cur.fetchone()[0] == 0                                  # RLS applies through views
            cur.execute("SELECT set_config('app.workspace_id', %s, true)", [str(a.pk)])
            cur.execute("SELECT count(*) FROM analytics.v_dataset")
            assert cur.fetchone()[0] == 1


def test_SEC05_runtime_role_has_no_ddl_superuser_or_bypassrls():
    with connection.cursor() as cur:
        cur.execute("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone() == (False, False, False, False)
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("CREATE TABLE evil (i int)")


def test_SEC05_every_workspace_table_has_forced_rls():
    with connection.cursor() as cur:
        cur.execute("""SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c
                       JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid
                       WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attname = 'workspace_id'""")
        rows = cur.fetchall()
    exempt = {"membership", "security_alert", "audit_event"}  # authz/system tables: app-layer scoped (documented)
    bad = [r for r in rows if r[0] not in exempt and not (r[1] and r[2])]
    assert rows and not bad, bad


def test_SEC05_published_data_immutable_for_app_role(two_workspaces):
    a, _, ds_a = two_workspaces
    for sql in ["UPDATE customer SET monthly_verified_income = 1", "DELETE FROM loan", "UPDATE dataset SET sha256 = 'x'",
                "DELETE FROM dataset"]:
        with pytest.raises(DatabaseError):
            with workspace_context(a.pk):
                with connection.cursor() as cur:
                    cur.execute(sql)
