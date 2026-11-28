"""UI / SQL workbench / report produce the same numbers for the same filter (spec §10), and an
end-to-end business flow works through HTTP: import -> analyse -> alert -> review -> report -> audit."""
import csv
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import Role
from apps.analytics import engine as E
from apps.audit.models import AuditEvent
from apps.datasets.synthetic import generate
from tests import factories as F


@pytest.fixture(scope="module")
def demo(django_db_blocker, tmp_path_factory):
    with django_db_blocker.unblock():
        ws = F.workspace()
        paths = generate(tmp_path_factory.mktemp("gen"), n_customers=1500, extra_loans=300, seed=42)
        from apps.datasets.importer import import_directory
        ds = import_directory(ws.pk, "demo", paths, "test", seed=42)
        return ws, ds, paths


def test_ui_sql_report_consistency(demo):
    ws, ds, _ = demo
    analyst = F.user(Role.ANALYST, ws)
    c = F.logged_in(analyst, ws)
    resp = c.get("/api/v1/portfolio?product=PERSONAL_LOAN").json()
    assert "data" in resp, resp
    api = resp["data"]
    engine_rows, _ = E.portfolio(F.ctx_for(ds), "PERSONAL_LOAN")
    assert [r["open_accounts"] for r in api] == [r["open_accounts"] for r in engine_rows]
    assert api[-1]["rate30_accounts"] == str(engine_rows[-1]["rate30_accounts"])
    page = c.post("/analytics/sql", {"template": "portfolio_monthly", "product": "PERSONAL_LOAN"}).content.decode()
    assert f"{engine_rows[-1]['open_accounts']}" in page
    r = c.post("/reports/create", {"report_type": "portfolio_monthly", "product": "PERSONAL_LOAN", "title": "c"})
    rep = c.get(r["Location"]).content.decode()
    assert str(engine_rows[-1]["rate30_accounts"]) in rep


def test_synthetic_generation_is_reproducible(tmp_path):
    a = generate(tmp_path / "a", n_customers=300, extra_loans=50, seed=42)
    b = generate(tmp_path / "b", n_customers=300, extra_loans=50, seed=42)
    for k in a:
        assert a[k].read_bytes() == b[k].read_bytes()
    c = generate(tmp_path / "c", n_customers=300, extra_loans=50, seed=7)
    assert a["monthly_snapshots"].read_bytes() != c["monthly_snapshots"].read_bytes()


def test_generated_data_contains_no_real_pii_patterns(demo):
    from apps.datasets.schemas import PII_PATTERNS
    _, _, paths = demo
    for p in paths.values():
        for line in p.read_text().splitlines()[1:200]:
            for cell in line.split(","):
                assert not any(rx.search(cell) for rx in PII_PATTERNS)


def test_end_to_end_business_flow_over_http(demo, tmp_path):
    ws = F.workspace()
    analyst, reviewer = F.user(Role.ANALYST, ws), F.user(Role.RISK_REVIEWER, ws)
    ac, rc = F.logged_in(analyst, ws), F.logged_in(reviewer, ws)
    r = ac.post("/datasets/imports", {"name": "e2e-batch", "declare_synthetic": "yes"})
    job = r["Location"].rsplit("/", 1)[-1]
    paths = generate(tmp_path / "e2e", n_customers=800, extra_loans=150, seed=11)
    for kind, p in paths.items():
        f = SimpleUploadedFile(f"{kind}.csv", p.read_bytes(), content_type="text/csv")
        assert ac.post(f"/datasets/imports/{job}/upload", {"kind": kind, "file": f}).status_code == 302
    assert ac.post(f"/datasets/imports/{job}/publish")["Location"] == "/datasets"
    for path in ["/portfolio", "/analytics/vintage", "/analytics/roll-rate", "/analytics/segments", "/analytics/stress"]:
        assert ac.get(path).status_code == 200
    assert ac.post("/alerts/run").status_code == 302
    alerts = rc.get("/api/v1/alerts").json()["data"]
    if alerts:
        aid = alerts[0]["id"]
        assert rc.post(f"/alerts/{aid}/transition", {"status": "INVESTIGATING", "reason": "check batch"}).status_code == 302
        assert rc.post(f"/alerts/{aid}/transition", {"status": "OPEN", "reason": "back"}).status_code == 409
    r = ac.post("/reports/create", {"report_type": "vintage_by_cohort", "title": "e2e"})
    rid = r["Location"].rsplit("/", 1)[-1]
    rc.post(f"/reports/{rid}/approve")
    F.reauth(rc)
    dl = rc.post(f"/reports/{rid}/download", {"reason": "e2e review"})
    assert dl.status_code == 200
    rows = list(csv.reader(io.StringIO(dl.content.decode("utf-8-sig"))))
    assert rows[0][0].startswith("# CreditLens")
    actions = set(AuditEvent.objects.filter(workspace_id=ws.pk).values_list("action", flat=True))
    assert {"import.started", "import.file_staged", "dataset.published", "analytics.query", "alerts.evaluated",
            "report.created", "report.approved", "report.downloaded"} <= actions


def test_roll_rate_page_single_month_dataset_shows_notice(tmp_path):
    ws = F.workspace()
    F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
              [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}])
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    r = c.get("/analytics/roll-rate")
    assert r.status_code == 200 and "沒有下一期資料" in r.content.decode()
