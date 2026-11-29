"""F02 field-mapping import: round-trip accuracy (synthetic -> interviewer-style single CSV -> mapping -> publish ->
metrics identical to the original dataset), safety (PII, header exclusion, temp-file lifecycle) and authz."""
import io
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import Role
from apps.analytics import engine as E
from apps.core.db import workspace_context
from apps.datasets import mapping as M
from apps.datasets.importer import import_directory
from apps.datasets.models import Dataset
from apps.datasets.practice import messy_bad_rows, to_external
from apps.datasets.synthetic import generate
from tests import factories as F

pytestmark = pytest.mark.fin

MAP = {"customer_id": "客戶編號", "loan_id": "貸款編號", "product": "產品", "origination_date": "撥款日", "snapshot_month": "資料月份",
       "principal_balance": "本金餘額", "dpd": "逾期天數", "account_state": "帳戶狀態", "original_amount": "核貸金額", "annual_rate": "年利率",
       "rate_type": "利率型態", "term_months": "期數", "remaining_term_months": "剩餘期數", "amount_due": "本期應繳", "amount_paid": "本期實繳",
       "first_due_date": "首期到期日", "collateral_value": "擔保品估值", "monthly_income": "月收入", "monthly_debt_payment": "每月應償債額",
       "unsecured_balance": "無擔保債務餘額", "card_limit": "信用卡額度"}


def _cfg(style):
    return {"encoding": "cp950" if style == "messy" else "utf-8-sig", "mapping": MAP, "value_maps": M.DEFAULT_VALUE_MAPS,
            "date_format": "%Y/%m/%d" if style == "messy" else "%Y-%m-%d", "thousands": style == "messy",
            "rate_unit": "percent" if style == "messy" else "decimal", "align_month_end": True, "exclude_invalid_rows": style == "messy"}


def _token(path):
    data = Path(path).read_bytes()
    return M.save_upload(io.BytesIO(data), len(data))


@pytest.fixture(scope="module", params=["clean", "messy"])
def pair(request, django_db_blocker, tmp_path_factory):
    with django_db_blocker.unblock():
        d = tmp_path_factory.mktemp(f"rt-{request.param}")
        paths = generate(d / "src", n_customers=700, extra_loans=140, seed=11)
        ws_a, ws_b = F.workspace(), F.workspace()
        orig = import_directory(ws_a.pk, "orig", paths, "test", seed=11)
        ext = to_external(paths, d / "ext.csv", request.param, extra_rows=messy_bad_rows() if request.param == "messy" else None)
        token = _token(ext)
        res = M.convert(token, _cfg(request.param), d / "conv")
        M.discard(token)
        mapped = import_directory(ws_b.pk, "mapped", res["paths"], "test", transformations=res["notes"], rejected_rows=res["excluded"])
        return F.ctx_for(orig), F.ctx_for(mapped), res, request.param


def test_round_trip_portfolio_vintage_roll_fpd_identical(pair):
    a, b, res, style = pair
    assert a.months == b.months
    for p in E.PRODUCTS:
        assert E.execute(a, "portfolio_monthly", {"product": p})[1] == E.execute(b, "portfolio_monthly", {"product": p})[1]
        assert E.execute(a, "vintage_by_cohort", {"product": p})[1] == E.execute(b, "vintage_by_cohort", {"product": p})[1]
        assert E.execute(a, "first_payment_default", {"product": p})[1] == E.execute(b, "first_payment_default", {"product": p})[1]
        for m in a.months[-4:-1]:
            assert E.execute(a, "roll_rate", {"product": p, "obs_month": m})[1] == E.execute(b, "roll_rate", {"product": p, "obs_month": m})[1]


def test_round_trip_groups_and_quality_identical(pair):
    a, b, _, _ = pair
    for dim in ("product", "cohort_quarter", "mob_band", "history_band"):
        assert E.execute(a, "group_event_rate", {"dimension": dim})[1] == E.execute(b, "group_event_rate", {"dimension": dim})[1]
    qa = [r for r in E.execute(a, "data_quality", {})[1] if r["metric"] != "income_missing_or_zero"]
    qb = [r for r in E.execute(b, "data_quality", {})[1] if r["metric"] != "income_missing_or_zero"]
    assert qa == qb


def test_transformations_recorded_and_bad_rows_excluded_only_when_chosen(pair):
    _, b, res, style = pair
    notes = " ".join(res["notes"])
    assert "合成代號" in notes and "未對應欄位 1 個" in notes          # 分行代碼 dropped, never stored
    if style == "messy":
        assert res["excluded"] == 5 and "排除驗證失敗之資料列 5 列" in notes and "對齊至當月月底" in notes and "千分位" in notes
        codes = {e["code"] for e in res["errors"]}
        assert {"INVALID_AMOUNT", "INVALID_DATE", "UNMAPPED_VALUE", "INVALID_INTEGER", "REQUIRED"} <= codes
    with workspace_context(b.workspace_id):
        ds = Dataset.objects.get(pk=b.dataset.pk)
        assert ds.notes == res["notes"] and "外部檔案欄位對應匯入" in ds.source_declaration


def test_bad_rows_reject_whole_file_by_default(tmp_path):
    paths = generate(tmp_path / "s", n_customers=120, extra_loans=10, seed=3)
    ext = to_external(paths, tmp_path / "x.csv", "messy", extra_rows=messy_bad_rows())
    cfg = {**_cfg("messy"), "exclude_invalid_rows": False}
    token = _token(ext)
    with pytest.raises(M.ImportRejected) as e:
        M.convert(token, cfg, tmp_path / "c")
    M.discard(token)
    assert e.value.code == "VALIDATION_FAILED" and len(e.value.errors) == 5
    assert all(set(x) == {"row", "column", "code"} for x in e.value.errors)          # no values echoed


def test_pii_columns_stripped_at_upload_then_rest_imports(tmp_path):
    """ADR-015: practice file 3 (has 身分證字號) -> that column is deleted from the temp file; the rest imports."""
    import re
    paths = generate(tmp_path / "s", n_customers=80, extra_loans=10, seed=4)
    ext = to_external(paths, tmp_path / "pii.csv", "clean", pii=True)
    token = _token(ext)
    with pytest.raises(M.ImportRejected):                        # before stripping, the defensive scan refuses it
        M.inspect(token, "utf-8-sig")
    removed = M.strip_pii(token, "utf-8-sig")
    assert removed == [{"name": "身分證類欄位", "reason": "欄位名稱"}]   # category, never the raw header
    raw = (Path(settings.STAGING_DIR) / f"map-{token}.upload").read_text(encoding="utf-8-sig")
    assert "身分證字號" not in raw and not re.search(r"[A-Z][12]\d{8}", raw)  # nothing personal persists on disk
    prof = M.inspect(token, "utf-8-sig")
    assert len(prof["suggest"]) == 21
    res = M.convert(token, {**_cfg("clean"), "removed_pii": removed}, tmp_path / "o")
    M.discard(token)
    assert any("已移除個資欄位 1 個" in n for n in res["notes"])
    for p in res["paths"].values():
        assert not re.search(r"[A-Z][12]\d{8}", p.read_text())


def test_pii_detected_by_content_under_innocent_header(tmp_path):
    body = "客戶編號,貸款編號,備註,金額\nC1,L1,0912345678,100\nC2,L2,ok,200\nbroken-row-with,A123456789\n"
    token = M.save_upload(io.BytesIO(body.encode()), len(body.encode()))
    removed = M.strip_pii(token, "utf-8-sig")
    assert removed == [{"name": "備註", "reason": "內容樣式"}]
    raw = (Path(settings.STAGING_DIR) / f"map-{token}.upload").read_text(encoding="utf-8-sig")
    assert "0912345678" not in raw and "A123456789" not in raw      # malformed row content discarded too
    assert raw.splitlines()[0] == "客戶編號,貸款編號,金額" and raw.count("\n") == 4   # malformed row kept as empty marker
    M.discard(token)


def test_phone_embedded_in_free_text_is_detected():
    body = "客戶編號,貸款編號,備註,金額\nC1,L1,請改撥 0920642301 謝謝,100\nC2,L2,手機0912-345-678,200\nC3,L3,,3090123456\n"
    token = M.save_upload(io.BytesIO(body.encode()), len(body.encode()))
    assert M.strip_pii(token, "utf-8-sig") == [{"name": "備註", "reason": "內容樣式"}]
    raw = (Path(settings.STAGING_DIR) / f"map-{token}.upload").read_text(encoding="utf-8-sig")
    assert "0920642301" not in raw and "0912-345-678" not in raw and "3090123456" in raw   # amounts are not mistaken for phones
    M.discard(token)


def test_national_id_used_as_customer_key_is_removed_not_pseudonymised(tmp_path):
    body = "身分證字號,貸款編號,金額\nA123456789,L1,100\n"
    token = M.save_upload(io.BytesIO(body.encode()), len(body.encode()))
    assert M.strip_pii(token, "utf-8-sig")[0]["name"] == "身分證類欄位"
    assert "customer_id" not in M.inspect(token, "utf-8-sig")["suggest"]
    M.discard(token)
    body = "姓名,電話,Email\n王小明,0912345678,a@b.c\n"
    token = M.save_upload(io.BytesIO(body.encode()), len(body.encode()))
    with pytest.raises(M.ImportRejected) as e:
        M.strip_pii(token, "utf-8-sig")
    assert e.value.code == "NO_NON_PERSONAL_COLUMNS" and not (Path(settings.STAGING_DIR) / f"map-{token}.upload").exists()
    assert M.PII_HEADER.search("客戶姓名") and M.PII_HEADER.search("mobile_phone") and M.PII_HEADER.search("聯絡電話")
    assert not M.PII_HEADER.search("客戶編號") and not M.PII_HEADER.search("customer_id") and not M.PII_HEADER.search("產品名稱")


def test_unmapped_required_and_mapping_to_unknown_column_rejected(tmp_path):
    paths = generate(tmp_path / "s", n_customers=60, extra_loans=5, seed=5)
    token = _token(to_external(paths, tmp_path / "c.csv", "clean"))
    with pytest.raises(M.ImportRejected) as e:
        M.convert(token, {**_cfg("clean"), "mapping": {**MAP, "dpd": ""}}, tmp_path / "o")
    assert e.value.code == "REQUIRED_FIELDS_NOT_MAPPED"
    with pytest.raises(M.ImportRejected) as e:
        M.convert(token, {**_cfg("clean"), "mapping": {**MAP, "dpd": "<script>"}}, tmp_path / "o")
    assert e.value.code == "INVALID_MAPPING"
    M.discard(token)


def test_temp_upload_expires_and_token_cannot_traverse(tmp_path):
    import os
    import time
    token = M.save_upload(io.BytesIO(b"a,b\n1,2\n"), 8)
    p = Path(settings.STAGING_DIR) / f"map-{token}.upload"
    assert p.exists() and oct(p.stat().st_mode)[-3:] == "600"
    os.utime(p, (time.time() - 4000, time.time() - 4000))
    assert M.purge_expired() >= 1 and not p.exists()
    for bad in ["../../etc/passwd", "x" * 32, "", "0" * 31]:
        with pytest.raises(M.MappingError):
            M._tmp_path(bad)


def test_http_flow_mapping_import_as_analyst_and_denied_for_reviewer(tmp_path):
    ws = F.workspace()
    paths = generate(tmp_path / "s", n_customers=150, extra_loans=20, seed=6)
    ext = to_external(paths, tmp_path / "e.csv", "clean")
    rc = F.logged_in(F.user(Role.RISK_REVIEWER, ws), ws)
    f = SimpleUploadedFile("e.csv", ext.read_bytes(), content_type="text/csv")
    assert rc.post("/datasets/map/upload", {"declare_synthetic": "yes", "encoding": "utf-8-sig", "file": f}).status_code == 403
    ac = F.logged_in(F.user(Role.ANALYST, ws), ws)
    f = SimpleUploadedFile("e.csv", ext.read_bytes(), content_type="text/csv")
    r = ac.post("/datasets/map/upload", {"declare_synthetic": "yes", "encoding": "utf-8-sig", "file": f})
    assert r.status_code == 302 and r["Location"] == "/datasets/map"
    page = ac.get("/datasets/map").content.decode()
    assert "步驟 2：確認欄位對應" in page and "CUST000001" not in page                       # values are not echoed
    form = {"name": "interview-file", "date_format": "%Y-%m-%d", "rate_unit": "decimal", "align_month_end": "yes"}
    form.update({f"map_{k}": v for k, v in MAP.items()})
    for fld, targets in M.DEFAULT_VALUE_MAPS.items():
        form.update({f"vm_{fld}_{t}": v for t, v in targets.items()})
    r = ac.post("/datasets/map/convert", form)
    assert r.status_code == 302 and r["Location"] == "/datasets"
    assert "外部檔案已轉換並發布" in ac.get("/datasets").content.decode()
    assert not list(Path(settings.STAGING_DIR).glob("conv-*"))
    assert ac.get("/portfolio").status_code == 200 and "外部檔案對應匯入" in ac.get("/portfolio").content.decode()


def test_header_with_markup_is_escaped(tmp_path):
    ws = F.workspace()
    body = "<script>alert(1)</script>,b\n1,2\n".encode()
    ac = F.logged_in(F.user(Role.ANALYST, ws), ws)
    ac.post("/datasets/map/upload", {"declare_synthetic": "yes", "encoding": "utf-8-sig",
                                     "file": SimpleUploadedFile("h.csv", body, content_type="text/csv")})
    page = ac.get("/datasets/map").content.decode()
    assert "<script>alert(1)</script>" not in page
    ac.post("/datasets/map/cancel")


def test_http_upload_with_pii_columns_shows_removed_list_and_imports(tmp_path):
    ws = F.workspace()
    paths = generate(tmp_path / "s", n_customers=120, extra_loans=10, seed=8)
    ext = to_external(paths, tmp_path / "p.csv", "clean", pii=True)
    ac = F.logged_in(F.user(Role.ANALYST, ws), ws)
    r = ac.post("/datasets/map/upload", {"declare_synthetic": "yes", "encoding": "utf-8-sig",
                                         "file": SimpleUploadedFile("p.csv", ext.read_bytes(), content_type="text/csv")})
    assert r["Location"] == "/datasets/map"
    page = ac.get("/datasets/map").content.decode()
    assert "已自動移除個資欄位 1 個" in page and "身分證類欄位" in page and "A1" not in page.split("步驟 2")[1][:5000]
    form = {"name": "pii-stripped", "date_format": "%Y-%m-%d", "rate_unit": "decimal", "align_month_end": "yes"}
    form.update({f"map_{k}": v for k, v in MAP.items()})
    for fld, targets in M.DEFAULT_VALUE_MAPS.items():
        form.update({f"vm_{fld}_{t}": v for t, v in targets.items()})
    assert ac.post("/datasets/map/convert", form)["Location"] == "/datasets"
    from apps.audit.models import AuditEvent
    ev = AuditEvent.objects.filter(action="import.map_uploaded", workspace_id=ws.pk).get()
    assert ev.meta["pii_columns_removed"] == 1
