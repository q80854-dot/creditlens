import csv
import io
import os

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import Role
from apps.core.csvsafe import safe_cell, write_csv
from apps.core.db import workspace_context
from apps.datasets import importer
from apps.datasets.models import Customer, Dataset, ImportJob, StgCustomer
from apps.datasets.schemas import header
from tests import factories as F

pytestmark = pytest.mark.sec
CUST_HDR = ",".join(header("customers")) + "\n"


def parse(kind, content: bytes):
    return importer.parse_file(kind, io.BytesIO(content), len(content))


@pytest.mark.parametrize("content,code", [
    (b"customer_key,monthly_verified_income,income_as_of_date,unsecured_balance,monthly_debt_payment,extra\n", "UNKNOWN_COLUMN"),
    (b"customer_key,monthly_verified_income\n", "HEADER_MISMATCH"),
    (CUST_HDR.encode("utf-8") + "SYN-C000001,5é000,,,\n".encode("latin-1"), "INVALID_ENCODING_UTF8"),
    (b"PK\x03\x04" + b"\x00" * 50, "FILE_TYPE_NOT_ALLOWED"),
    (b"\xd0\xcf\x11\xe0" + b"\x00" * 50, "FILE_TYPE_NOT_ALLOWED"),
    (b"<html><script>alert(1)</script></html>", "FILE_TYPE_NOT_ALLOWED"),
    (b"MZ\x90\x00binary", "FILE_TYPE_NOT_ALLOWED"),
    (CUST_HDR.encode() + b"SYN-C000001,=1+1,,,\n", "VALIDATION_FAILED"),
    (CUST_HDR.encode() + b"SYN-C000001,-500.00,,,\n", "VALIDATION_FAILED"),
    (CUST_HDR.encode() + b"SYN-C000001,1e5,,,\n", "VALIDATION_FAILED"),
    (CUST_HDR.encode() + b"A123456789,1000,,,\n", "PII_SUSPECTED"),
    (CUST_HDR.encode() + b"SYN-C000001,0912345678,,,\n", "PII_SUSPECTED"),
    (CUST_HDR.encode() + b"SYN-C000001,1000,,,\nSYN-C000001,1000,,,\n", "VALIDATION_FAILED"),
    (CUST_HDR.encode() + b'"SYN-C000001\nx",1000,,,\n', "VALIDATION_FAILED"),
    (b"", "EMPTY_FILE"),
])
def test_SEC09_invalid_csv_rejected(content, code):
    with pytest.raises(importer.ImportRejected) as e:
        parse("customers", content)
    assert e.value.code == code


def test_SEC09_errors_never_echo_raw_values():
    secret_like = "SYN-C000001,=HYPERLINK(\"http://x\"),,,\n"
    with pytest.raises(importer.ImportRejected) as e:
        parse("customers", (CUST_HDR + secret_like).encode())
    dumped = repr(e.value.errors)
    assert "HYPERLINK" not in dumped and "http://x" not in dumped
    assert e.value.errors[0] == {"row": 2, "column": "monthly_verified_income", "code": "INVALID_AMOUNT"}


@pytest.mark.parametrize("name,ok", [("customers.csv", True), ("../../etc/passwd.csv", False), ("a\x00.csv", False),
                                     ("evil‮gpj.csv", False), ("data.csv.exe", False), ("data.xlsx", False), (".hidden.csv", False),
                                     ("a\r\nb.csv", False)])
def test_SEC09_filename_rules(name, ok):
    assert importer.safe_filename_ok(name) is ok


def test_SEC10_limits_rows_field_length(settings):
    settings.IMPORT_MAX_ROWS = 3
    body = CUST_HDR + "".join(f"SYN-C{i:06d},1000,,,\n" for i in range(1, 6))
    with pytest.raises(importer.ImportRejected) as e:
        parse("customers", body.encode())
    assert e.value.code == "TOO_MANY_ROWS" and e.value.status == 413
    settings.IMPORT_MAX_ROWS = 250_000
    with pytest.raises(importer.ImportRejected) as e:
        parse("customers", (CUST_HDR + "SYN-C000001," + "9" * 300 + ",,,\n").encode())
    assert e.value.errors[0]["code"] == "FIELD_TOO_LONG"
    big = b"x" * (settings.IMPORT_MAX_FILE_BYTES + 1)
    with pytest.raises(importer.ImportRejected) as e:
        importer.parse_file("customers", io.BytesIO(big), len(big))
    assert e.value.status == 413


def test_SEC10_http_upload_over_limit_returns_413(settings):
    settings.IMPORT_MAX_FILE_BYTES = 1024
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    with workspace_context(ws.pk):
        job = ImportJob.objects.create(workspace=ws, name="j", actor_id="x", declared_synthetic=True)
    f = SimpleUploadedFile("customers.csv", (CUST_HDR + "SYN-C000001,1000,,,\n" * 200).encode(), content_type="text/csv")
    r = c.post(f"/datasets/imports/{job.pk}/upload", {"kind": "customers", "file": f})
    assert r.status_code == 413


def test_SEC11_failed_publish_rolls_back_and_purges_staging(tmp_path):
    ws = F.workspace()
    paths = F.write_csvs(tmp_path / "bad", [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(2)}],  # orphan FK
                         [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}])
    with pytest.raises(importer.ImportRejected) as e:
        importer.import_directory(ws.pk, "bad", paths, "test")
    assert e.value.code == "CROSS_FILE_VALIDATION_FAILED"
    assert {x["code"] for x in e.value.errors} >= {"LOAN_CUSTOMER_FK_MISSING"}
    with workspace_context(ws.pk):
        assert Dataset.objects.count() == 0 and Customer.objects.count() == 0
        job = ImportJob.objects.get()
        assert job.status == "FAILED" and StgCustomer.objects.filter(job=job).count() == 0


@pytest.mark.parametrize("snaps,code", [
    ([{"loan_key": "SYN-L000001", "snapshot_month_end": "2026-01-31", "account_state": "CLOSED"},
      {"loan_key": "SYN-L000001", "snapshot_month_end": "2026-02-28", "account_state": "OPEN"}], "TERMINAL_STATE_REOPENED"),
    ([{"loan_key": "SYN-L000001", "snapshot_month_end": "2025-11-30"}], "SNAPSHOT_BEFORE_ORIGINATION"),
])
def test_SEC11_business_rule_violations_not_silently_fixed(tmp_path, snaps, code):
    ws = F.workspace()
    with pytest.raises(importer.ImportRejected) as e:
        F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}], snaps)
    assert code in {x["code"] for x in e.value.errors}


def test_SEC11_non_month_end_rejected():
    body = ",".join(header("monthly_snapshots")) + "\nSYN-L000001,2026-01-15,1.00,,,1.00,1.00,0,OPEN,,\n"
    with pytest.raises(importer.ImportRejected) as e:
        parse("monthly_snapshots", body.encode())
    assert e.value.errors[0]["code"] == "NOT_MONTH_END"


def test_SEC11_reimport_same_content_is_idempotent(tmp_path):
    ws = F.workspace()
    rows = ([{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}])
    a = F.publish(ws, tmp_path, *rows, name="same")
    b = F.publish(ws, tmp_path, *rows, name="same")
    assert a.pk == b.pk and a.sha256 == b.sha256
    with workspace_context(ws.pk):
        assert Dataset.objects.count() == 1 and Customer.objects.count() == 1


def test_SEC11_upload_temp_files_removed_and_no_raw_download(tmp_path):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    with workspace_context(ws.pk):
        job = ImportJob.objects.create(workspace=ws, name="j", actor_id="x", declared_synthetic=True)
    before = set(os.listdir(settings.STAGING_DIR))
    f = SimpleUploadedFile("customers.csv", (CUST_HDR + "SYN-C000001,1000.00,,,\n").encode(), content_type="text/csv")
    r = c.post(f"/datasets/imports/{job.pk}/upload", {"kind": "customers", "file": f})
    assert r.status_code == 302
    assert set(os.listdir(settings.STAGING_DIR)) - before == set()
    from django.urls import get_resolver
    assert not any("raw" in str(p.pattern) or "download" in str(p.pattern) and "reports" not in str(p.pattern)
                   for p in get_resolver().url_patterns)
    with workspace_context(ws.pk):
        assert ImportJob.objects.get(pk=job.pk).file_rows == {"customers": 1}


def test_SEC11_pii_upload_rejects_whole_batch(tmp_path):
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    with workspace_context(ws.pk):
        job = ImportJob.objects.create(workspace=ws, name="j", actor_id="x", declared_synthetic=True)
    f = SimpleUploadedFile("customers.csv", (CUST_HDR + "A123456789,1000.00,,,\n").encode(), content_type="text/csv")
    c.post(f"/datasets/imports/{job.pk}/upload", {"kind": "customers", "file": f})
    page = c.get(f"/datasets/imports/{job.pk}").content.decode()
    assert "PII_SUSPECTED" in page and "A123456789" not in page
    with workspace_context(ws.pk):
        assert ImportJob.objects.get(pk=job.pk).status == "FAILED"


@pytest.fixture
def report_env(tmp_path):
    ws, other = F.workspace(), F.workspace()
    months = ["2026-01-31", "2026-02-28"]
    ds = F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                   [{"loan_key": F.lk(1), "snapshot_month_end": m} for m in months])
    analyst, rev1, rev2 = F.user(Role.ANALYST, ws), F.user(Role.RISK_REVIEWER, ws), F.user(Role.RISK_REVIEWER, ws)
    ac = F.logged_in(analyst, ws)
    r = ac.post("/reports/create", {"report_type": "portfolio_monthly", "title": "t"})
    rid = r["Location"].rsplit("/", 1)[-1]
    return ws, other, ds, ac, F.logged_in(rev1, ws), F.logged_in(rev2, ws), rid, rev1


def test_SEC12_export_requires_role_approval_reauth_reason(report_env):
    ws, other, ds, ac, r1, r2, rid, rev1 = report_env
    assert ac.post(f"/reports/{rid}/download", {"reason": "need it"}).status_code == 403     # analyst cannot export
    F.reauth(r1)
    assert r1.post(f"/reports/{rid}/download", {"reason": "need it"}).status_code == 409     # draft
    assert r1.post(f"/reports/{rid}/approve").status_code == 302
    r2c = r2
    resp = r2c.post(f"/reports/{rid}/download", {"reason": "need it", "next": f"/reports/{rid}"})
    assert resp.status_code == 302 and resp["Location"].startswith("/reauth")                # no recent re-auth
    F.reauth(r2c)
    assert r2c.post(f"/reports/{rid}/download", {"reason": ""}).status_code == 400            # reason required
    resp = r2c.post(f"/reports/{rid}/download", {"reason": "monthly review"})
    assert resp.status_code == 200 and resp["Content-Disposition"].startswith("attachment")
    body = resp.content.decode("utf-8-sig")
    assert "SYNTHETIC / RESEARCH ONLY" in body and f"report_id={rid}" in body
    assert "SYN-C" not in body and "SYN-L" not in body
    assert r2c.get(f"/reports/{rid}/download").status_code == 405
    from apps.audit.models import AuditEvent
    ev = AuditEvent.objects.filter(action="report.downloaded", resource_id=rid).get()
    assert ev.meta["reason"] == "monthly review" and ev.meta["rows"] == 2


def test_SEC12_self_approval_forbidden_and_expired_not_downloadable(report_env):
    ws, other, ds, ac, r1, r2, rid, rev1 = report_env
    rr = r1.post("/reports/create", {"report_type": "dpd_by_product", "title": "own"})
    own = rr["Location"].rsplit("/", 1)[-1]
    assert r1.post(f"/reports/{own}/approve").status_code == 403
    r1.post(f"/reports/{rid}/approve")
    from django.utils import timezone

    from apps.reports.models import Report
    with workspace_context(ws.pk):
        rep = Report.objects.get(pk=rid)
        old = Report.objects.create(workspace=ws, dataset=ds, metric_run=rep.metric_run, report_type="x", title="old", status="APPROVED",
                                    created_by="a", approved_by="b", content="a\r\n", content_hash="h", row_count=0,
                                    expires_at=timezone.now() - timezone.timedelta(days=1))
    F.reauth(r2)
    assert r2.post(f"/reports/{old.pk}/download", {"reason": "need it"}).status_code == 404


def test_SEC12_export_rate_limit(report_env, settings):
    ws, other, ds, ac, r1, r2, rid, rev1 = report_env
    r1.post(f"/reports/{rid}/approve")
    settings.RATE_LIMITS = {**settings.RATE_LIMITS, "export": (2, 3600)}
    F.reauth(r2)
    codes = [r2.post(f"/reports/{rid}/download", {"reason": "batch pull"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


@pytest.mark.parametrize("value", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\t=1", "\r=1", " =1", " =1", "＝1+1", "\x01=1"])
def test_SEC13_formula_injection_neutralised(value):
    out = safe_cell(value)
    assert out.startswith("'")
    text = write_csv([], ["v"], [{"v": value}])
    row = list(csv.reader(io.StringIO(text)))[1][0]
    assert row.startswith("'")


def test_SEC13_numbers_stay_numeric():
    from decimal import Decimal
    assert safe_cell(Decimal("-12.50")) == "-12.50" and safe_cell(-3) == "-3" and safe_cell(None) == "N/A"


def test_SEC13_differencing_guard_on_product_filter(tmp_path):
    from apps.analytics import engine as E
    ws = F.workspace()
    customers, loans, snaps = [], [], []
    plan = [("PERSONAL_LOAN", 40), ("CREDIT_CARD", 5)]  # same cohort; CC cell tiny
    i = 0
    for prod, n in plan:
        for _ in range(n):
            i += 1
            customers.append({"customer_key": F.ck(i)})
            loans.append({"loan_key": F.lk(i), "customer_key": F.ck(i), "product": prod, "origination_date": "2025-02-10"})
            snaps.append({"loan_key": F.lk(i), "snapshot_month_end": "2026-01-31", "dpd": "40" if i % 3 == 0 else "0"})
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    allp, _ = E.segments(F.ctx_for(ds), "cohort_quarter", "ALL")
    pl, _ = E.segments(F.ctx_for(ds), "cohort_quarter", "PERSONAL_LOAN")
    assert allp["rows"][0]["n"] == 45 and allp["rows"][0]["suppressed"] is None
    # all - PL would reveal the 5-account CC cell, so PL view is suppressed
    assert pl["rows"][0]["suppressed"] == "DIFFERENCING_GUARD" and pl["rows"][0]["n"] is None


def test_export_rate_limit_denial_is_kept_in_audit_log(report_env, monkeypatch):
    """Security review 2026-11-29: the denial was written inside the rolled-back transaction, so EXPORT_LIMIT never fired."""
    from apps.audit.models import AuditEvent
    from apps.reports import views as RV
    ws, other, ds, ac, r1, r2, rid, rev1 = report_env
    F.reauth(r1)
    assert r1.post(f"/reports/{rid}/approve").status_code == 302
    F.reauth(r2)
    monkeypatch.setattr(RV, "rate_hit", lambda kind, key: (False, 60))
    resp = r2.post(f"/reports/{rid}/download", {"reason": "monthly review"})
    assert resp.status_code == 429
    assert AuditEvent.objects.filter(action="report.export_rate_limited", resource_id=rid).exists()
