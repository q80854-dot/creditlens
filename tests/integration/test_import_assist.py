"""Import assistance (2026-11-29): auto-detection, dry-run check, explained errors, downloadable error list, templates."""
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import Role
from apps.audit.models import AuditEvent
from apps.datasets import mapping as M
from apps.datasets.models import MappingTemplate
from tests import factories as F

PRACTICE = Path(__file__).resolve().parents[2] / "docs" / "practice"


def _upload(c, name, enc="auto"):
    body = (PRACTICE / name).read_bytes()
    return c.post("/datasets/map/upload", {"declare_synthetic": "yes", "encoding": enc,
                                           "file": SimpleUploadedFile("f.csv", body, content_type="text/csv")})


def _form_from_page(c):
    """What the browser would submit: the auto-selected mapping and options."""
    s = c.session["map_upload"]
    prof = M.inspect(s["token"], s["encoding"])
    det = M.detect_options(s["token"], s["encoding"])
    form = {"name": "assist-test", "date_format": det["date_format"], "rate_unit": det["rate_unit"]}
    if det["thousands"]:
        form["thousands"] = "yes"
    if det["align_month_end"]:
        form["align_month_end"] = "yes"
    form.update({f"map_{k}": v for k, v in prof["suggest"].items()})
    for fld, targets in M.DEFAULT_VALUE_MAPS.items():
        form.update({f"vm_{fld}_{t}": v for t, v in targets.items()})
    return form


def test_auto_detects_big5_dates_thousands_and_percent():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    assert _upload(c, "practice_2_messy_big5.csv").status_code == 302
    s = c.session["map_upload"]
    assert s["orig_encoding"] == "cp950" and s["detected_encoding"]
    det = M.detect_options(s["token"], s["encoding"])
    assert det["date_format"] == "%Y/%m/%d" and det["thousands"] and det["rate_unit"] == "percent"
    page = c.get("/datasets/map").content.decode()
    assert "系統已自動判斷" in page and "Big5" in page and "已依檔案內容自動預選" in page
    c.post("/datasets/map/cancel")


def test_dry_run_check_reports_problems_in_plain_words_and_imports_nothing():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    _upload(c, "practice_2_messy_big5.csv")
    from apps.datasets.models import Dataset
    with F.in_ws(ws):
        before = Dataset.objects.filter(workspace=ws).count()
    r = c.post("/datasets/map/check", _form_from_page(c))
    assert r.status_code == 302 and r["Location"].endswith("#check")
    page = c.get("/datasets/map").content.decode()
    assert "檢查結果（尚未匯入）" in page and "5 列有問題" in page and "怎麼修" in page
    assert "金額不是有效的非負數字" in page and "產品／狀態／利率型態的值不在對應清單中" in page
    with F.in_ws(ws):
        assert Dataset.objects.filter(workspace=ws).count() == before        # nothing imported by the check
    csv_body = c.get("/datasets/map/errors.csv").content.decode("utf-8-sig")
    assert "INVALID_AMOUNT" in csv_body and "how_to_fix" in csv_body
    assert "車貸" not in csv_body and "abc" not in csv_body and "CUST0" not in csv_body   # never raw values
    assert AuditEvent.objects.filter(action="import.map_errors_downloaded", workspace_id=ws.pk).exists()
    c.post("/datasets/map/cancel")


def test_template_save_apply_and_workspace_isolation():
    ws, other = F.workspace(), F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    _upload(c, "practice_2_messy_big5.csv")
    form = {**_form_from_page(c), "template_name": "月報格式A"}
    r = c.post("/datasets/map/templates", form)
    assert r.status_code == 302 and "template=" in r["Location"]
    with F.in_ws(ws):
        t = MappingTemplate.objects.get(workspace=ws, name="月報格式A")
        assert t.config["date_format"] == "%Y/%m/%d" and t.config["mapping"]["loan_id"] == "貸款編號"
        assert "CUST000001" not in str(t.config)                              # names and options only
    with F.in_ws(other):
        assert not MappingTemplate.objects.filter(name="月報格式A").exists()   # RLS: other workspace sees nothing
    page = c.get(r["Location"]).content.decode()
    assert "已套用範本「月報格式A」" in page
    rev = F.logged_in(F.user(Role.RISK_REVIEWER, ws), ws)
    assert rev.post("/datasets/map/templates", {"template_name": "x"}).status_code == 403
    c.post("/datasets/map/cancel")


def test_rejection_shows_meaning_and_fix():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    _upload(c, "practice_2_messy_big5.csv")
    form = _form_from_page(c)
    c.post("/datasets/map/convert", form)                                       # default: whole file rejected
    page = c.get("/datasets/map").content.decode()
    assert "部分資料列有錯誤，整份未匯入" in page and "怎麼處理" in page and "下載完整錯誤清單" in page
    c.post("/datasets/map/cancel")


def test_successful_import_gives_plain_summary():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    _upload(c, "practice_1_clean_utf8.csv")
    r = c.post("/datasets/map/convert", _form_from_page(c))
    assert r.status_code == 302 and r["Location"] == "/datasets"
    page = c.get("/datasets").content.decode()
    assert "成功匯入" in page and "沒有任何列被排除" in page and "看主管摘要" in page


def test_every_error_code_has_an_explanation():
    import re
    src = (Path(M.__file__)).read_text(encoding="utf-8") + (Path(M.__file__).with_name("importer.py")).read_text(encoding="utf-8")
    codes = set(re.findall(r'MappingError\("([A-Z_]+)"\)', src)) | set(re.findall(r'"code": "([A-Z_]+)"', src))
    codes -= {"PII_SUSPECTED"} if "PII_SUSPECTED" in M.ERROR_HELP else set()
    missing = [x for x in codes if x not in M.ERROR_HELP]
    assert not missing, missing
