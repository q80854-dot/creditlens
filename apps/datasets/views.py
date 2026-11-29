import io
import time
import uuid
from pathlib import Path

from django.conf import settings

from django.db import connection
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.authz import ANALYST, BUSINESS_ROLES, workspace_view
from apps.accounts.services import rate_hit
from apps.analytics import engine as E
from apps.audit import service as audit
from apps.core.errors import AppError
from apps.core.db import workspace_context

from . import importer
from .context import current_dataset
from .models import Dataset, ImportJob, MappingTemplate
from .schemas import KIND_LABELS, KINDS, SCHEMAS, header



def _large_hint():
    from .mapping import LARGE_FILE_HINT
    return LARGE_FILE_HINT

@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def datasets_view(request):
    ctx = current_dataset(request, required=False)
    datasets = Dataset.objects.filter(workspace_id=request.workspace.pk).order_by("-created_at")
    jobs = ImportJob.objects.filter(workspace_id=request.workspace.pk).order_by("-started_at")[:10]
    dq = None
    if ctx:
        dq_rows, _ = E.data_quality(ctx)
        summary = [r for r in dq_rows if r["metric"] != "missing_month_after_open"]
        months = {}
        for r in dq_rows:
            if r["metric"] == "missing_month_after_open" and r["denominator"] is not None:   # suppressed rows excluded
                agg = months.setdefault(r["month"], [0, 0])
                agg[0] += r["numerator"]
                agg[1] += r["denominator"]
        worst = sorted([r for r in dq_rows if r["metric"] == "missing_month_after_open" and r["rate"] is not None],
                       key=lambda r: r["rate"], reverse=True)[:5]
        dq = {"summary": summary, "monthly": [(m, v[0], v[1], E.ratio(v[0], v[1])) for m, v in sorted(months.items())],
              "worst": worst}
    return render(request, "datasets/datasets.html", {
        "datasets": datasets, "jobs": jobs, "ds": request.dataset, "dq": dq, "kinds": [(k, KIND_LABELS[k]) for k in KINDS],
        "can_import": request.membership.role == ANALYST, "map_done": request.session.pop("map_done", None)})


@require_POST
@workspace_view(roles=BUSINESS_ROLES)
def select_dataset(request):
    try:
        ds_id = uuid.UUID(request.POST.get("dataset_id", ""))
    except ValueError:
        raise AppError(400, "BAD_DATASET", "資料版本參數不正確。") from None
    ds = get_object_or_404(Dataset, pk=ds_id, workspace_id=request.workspace.pk)
    request.session["dataset_id"] = str(ds.pk)
    audit.record("dataset.selected", actor=request.user, workspace_id=request.workspace.pk, resource_type="dataset", resource_id=str(ds.pk))
    nxt = request.POST.get("next", "/portfolio")
    return redirect(nxt if nxt in ("/portfolio", "/datasets", "/analytics/vintage", "/analytics/segments") else "/portfolio")


@require_GET
@workspace_view(roles=BUSINESS_ROLES, rate=None)
def schema_template(request, kind):
    if kind not in SCHEMAS:
        raise AppError(404, "NOT_FOUND")
    resp = HttpResponse(",".join(header(kind)) + "\n", content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="creditlens_{kind}_template_v1.csv"'
    return resp


@require_POST
@workspace_view(roles=[ANALYST], rate="import")
def import_start(request):
    name = (request.POST.get("name") or "").strip()
    if not name or len(name) > 60 or not all(ch.isalnum() or ch in "-_ " for ch in name):
        raise AppError(400, "INVALID_NAME", "資料集名稱僅允許英數、空白、- 與 _，最長 60 字。")
    if request.POST.get("declare_synthetic") != "yes":
        raise AppError(400, "SOURCE_DECLARATION_REQUIRED", "必須聲明資料為合成資料、不含真實個資，才可匯入。")
    job = ImportJob.objects.create(workspace_id=request.workspace.pk, name=name, actor_id=str(request.user.pk), declared_synthetic=True)
    audit.record("import.started", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job", resource_id=str(job.pk))
    return redirect(f"/datasets/imports/{job.pk}")


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def import_detail(request, job_id):
    job = get_object_or_404(ImportJob, pk=job_id, workspace_id=request.workspace.pk)
    return render(request, "datasets/import.html", {"job": job, "kinds": [(k, KIND_LABELS[k], job.file_rows.get(k), job.file_hashes.get(k)) for k in KINDS],
                                                    "can_import": request.membership.role == ANALYST,
                                                    "errors": request.session.pop(f"import_err_{job.pk}", None)})


def _reject(request, job, e: importer.ImportRejected):
    """Persist safe error codes (row/column/code only, no values) and fail closed."""
    request.session[f"import_err_{job.pk}"] = {"code": e.code, "errors": e.errors[:50]}
    if e.code == "PII_SUSPECTED":
        # reject the whole batch: nothing from it is kept
        importer.fail_job(job, [e.code], request.user)
    else:
        audit.record("import.file_rejected", actor=request.user, workspace_id=job.workspace_id, resource_type="import_job",
                     resource_id=str(job.pk), outcome="FAILURE", reason_code=e.code, meta={"errors": len(e.errors)})


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def import_upload(request, job_id):
    job = get_object_or_404(ImportJob.objects.select_for_update(), pk=job_id, workspace_id=request.workspace.pk)
    kind = request.POST.get("kind")
    if kind not in SCHEMAS:
        raise AppError(400, "UNKNOWN_SCHEMA", "未知的檔案種類。")
    if getattr(request, "upload_too_large", False):
        raise AppError(413, "FILE_TOO_LARGE", "檔案超過網頁 25 MiB 上限。" + _large_hint())
    f = request.FILES.get("file")
    if f is None:
        raise AppError(400, "FILE_REQUIRED", "請選擇 CSV 檔案。")
    try:
        if not importer.safe_filename_ok(f.name):
            raise importer.ImportRejected("BAD_FILENAME")
        f.seek(0)
        n, sha = importer.stage_file(job, kind, f, f.size)
        audit.record("import.file_staged", actor=request.user, workspace_id=job.workspace_id, resource_type="import_job",
                     resource_id=str(job.pk), meta={"kind": kind, "rows": n})
    except importer.ImportRejected as e:
        _reject(request, job, e)
    finally:
        f.close()  # TemporaryUploadedFile is deleted on close; original name is never stored
    return redirect(f"/datasets/imports/{job.pk}")


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def import_publish(request, job_id):
    # row lock: concurrent publish/upload of the same job serialise; the second sees status != STAGING
    job = get_object_or_404(ImportJob.objects.select_for_update(), pk=job_id, workspace_id=request.workspace.pk)
    if job.status != "STAGING":
        raise AppError(409, "JOB_NOT_STAGING", "此匯入批次已結束。")
    sid = connection.savepoint()
    try:
        ds = importer.publish(job, request.user)
        connection.savepoint_commit(sid)
    except importer.ImportRejected as e:
        connection.savepoint_rollback(sid)
        request.session[f"import_err_{job.pk}"] = {"code": e.code, "errors": e.errors[:50]}
        if e.code not in ("MISSING_FILES", "SOURCE_DECLARATION_REQUIRED"):
            importer.fail_job(ImportJob.objects.get(pk=job.pk), [e.code] + [x["code"] for x in e.errors], request.user)
        return redirect(f"/datasets/imports/{job.pk}")
    request.session["dataset_id"] = str(ds.pk)
    return redirect("/datasets")


_ = (io, workspace_context, rate_hit)


# ---------------------------------------------------------------- external file field-mapping import (F02)
def _map_session(request):
    s = request.session.get("map_upload")
    if not s or s.get("ws") != str(request.workspace.pk):
        return None
    return s


@require_POST
@workspace_view(roles=[ANALYST], rate="import")
def map_upload(request):
    from . import mapping as M
    M.purge_expired()
    if request.POST.get("declare_synthetic") != "yes":
        raise AppError(400, "SOURCE_DECLARATION_REQUIRED", "必須聲明檔案為合成或公開測試資料、不含真實個資。")
    if getattr(request, "upload_too_large", False):
        raise AppError(413, "FILE_TOO_LARGE", "檔案超過網頁 25 MiB 上限。" + _large_hint())
    f = request.FILES.get("file")
    if f is None:
        raise AppError(400, "FILE_REQUIRED", "請選擇 CSV 檔案。")
    enc = request.POST.get("encoding", "utf-8-sig")
    old = _map_session(request)
    if old:
        M.discard(old["token"])
    try:
        if not importer.safe_filename_ok(f.name):
            raise importer.ImportRejected("BAD_FILENAME")
        f.seek(0)
        token = M.save_upload(f, f.size)
    except importer.ImportRejected as e:
        request.session["map_error"] = {"code": e.code, "errors": e.errors[:50]}
        audit.record("import.map_rejected", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                     outcome="FAILURE", reason_code=e.code)
        return redirect("/datasets/map")
    finally:
        f.close()
    try:
        detected_enc = None
        if enc == "auto":
            enc = detected_enc = M.detect_encoding(token)   # UTF-8 first, then Big5; never anything else
        removed = M.strip_pii(token, enc)   # data minimisation: personal-data columns deleted from the temp file now
        profile = M.inspect(token, "utf-8-sig")       # defensive re-check + encoding/structure validation
        detected = M.detect_options(token, "utf-8-sig")
    except importer.ImportRejected as e:
        M.discard(token)       # nothing kept
        request.session["map_error"] = {"code": e.code, "errors": e.errors[:50]}
        audit.record("import.map_rejected", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                     outcome="FAILURE", reason_code=e.code)
        return redirect("/datasets/map")
    request.session["map_upload"] = {"token": token, "encoding": "utf-8-sig", "orig_encoding": enc, "removed_pii": removed,
                                     "ws": str(request.workspace.pk), "ts": time.time(), "detected_encoding": bool(detected_enc),
                                     "profile": profile, "detected": detected}   # parsed once at upload; page views never re-parse
    audit.record("import.map_uploaded", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                 meta={"encoding": enc, "pii_columns_removed": len(removed)})
    return redirect("/datasets/map")


@require_GET
@workspace_view(roles=[ANALYST])
def map_view(request):
    from . import mapping as M
    M.purge_expired()
    s = _map_session(request)
    err = request.session.pop("map_error", None)
    profile = None
    if s:
        if M.alive(s["token"]) and s.get("profile"):
            profile = s["profile"]
        else:
            M.discard(s["token"])
            request.session.pop("map_upload", None)
            err = {"code": "UPLOAD_EXPIRED", "errors": []}
            s = None
    posted = request.session.pop("map_form", None)
    detected, applied = None, None
    templates = list(MappingTemplate.objects.filter(workspace_id=request.workspace.pk).order_by("name"))
    if s and profile:
        hdr = [c["name"] for c in profile["columns"]]
        tid = request.GET.get("template")
        if tid:                       # an explicitly chosen template wins over the last form state
            t = next((x for x in templates if str(x.pk) == tid), None)
            if t:
                missing = [c for c in t.config.get("mapping", {}).values() if c and c not in hdr]
                applied = {"name": t.name, "missing": missing}
                if not missing:
                    posted = {**t.config, "name": ""}
        if posted is None:
            detected = s.get("detected")
            if detected:
                posted = {"mapping": profile["suggest"], "value_maps": M.DEFAULT_VALUE_MAPS, "name": "",
                          "date_format": detected["date_format"] or "%Y-%m-%d", "thousands": detected["thousands"],
                          "rate_unit": detected["rate_unit"], "align_month_end": detected["align_month_end"],
                          "exclude_invalid_rows": False, "auto": True}
    check = request.session.pop("map_check", None)
    if err:
        err["help"] = [(e, *M.explain(e["code"])) for e in err.get("errors", [])]
        err["summary"] = M.explain(err["code"])
    return render(request, "datasets/map.html", {
        "s": s, "profile": profile, "error": err, "fields": M.FIELDS, "encodings": M.ENCODINGS.items(),
        "date_formats": M.DATE_FORMATS.items(), "value_maps": (posted or {}).get("value_maps") or M.DEFAULT_VALUE_MAPS,
        "posted": posted, "detected": detected, "templates": templates, "applied": applied, "check": check, "field_use": M.FIELD_USE,
        "has_error_list": bool(request.session.get("map_errors_full")),
        "expires_min": int((M.TTL_SECONDS - (time.time() - s["ts"])) / 60) if s else None})


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def map_convert(request):
    import shutil

    from . import mapping as M
    s = _map_session(request)
    if not s:
        raise AppError(404, "UPLOAD_EXPIRED", "上傳的檔案已過期或不存在，請重新上傳。")
    name = (request.POST.get("name") or "").strip()
    if not name or len(name) > 60 or not all(ch.isalnum() or ch in "-_ " for ch in name):
        raise AppError(400, "INVALID_NAME", "資料集名稱僅允許英數、空白、- 與 _，最長 60 字。")
    cfg = _cfg_from_post(request, s, name)
    out = Path(settings.STAGING_DIR) / f"conv-{uuid.uuid4().hex}"
    try:
        res = M.convert(s["token"], cfg, out)
        ds = importer.import_directory(request.workspace.pk, name, res["paths"], request.user, transformations=res["notes"],
                                       rejected_rows=res["excluded"])
    except importer.ImportRejected as e:
        _remember_errors(request, e)
        audit.record("import.map_rejected", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                     outcome="FAILURE", reason_code=e.code, meta={"errors": len(e.errors)})
        return redirect("/datasets/map")
    finally:
        shutil.rmtree(out, ignore_errors=True)   # converted CSVs never persist
    M.discard(s["token"])                          # uploaded file deleted after successful conversion
    for k in ("map_upload", "map_form", "map_errors_full", "map_check"):
        request.session.pop(k, None)
    request.session["dataset_id"] = str(ds.pk)
    request.session["map_done"] = {"rows": res["rows"], "excluded": res["excluded"], "notes": res["notes"], "dataset": f"{ds.name} v{ds.version}",
                                   "plain": _import_plain(res)}
    audit.record("import.map_converted", actor=request.user, workspace_id=request.workspace.pk, resource_type="dataset",
                 resource_id=str(ds.pk), meta={"rows": res["rows"], "excluded": res["excluded"]})
    return redirect("/datasets")


def _cfg_from_post(request, s, name=""):
    from . import mapping as M
    mapping = {f: request.POST.get(f"map_{f}", "") for f in M.FIELD_KEYS}
    value_maps = {f: {t: request.POST.get(f"vm_{f}_{t}", "")[:300] for t in targets} for f, targets in M.DEFAULT_VALUE_MAPS.items()}
    cfg = {"encoding": s["encoding"], "orig_encoding": s.get("orig_encoding", s["encoding"]), "removed_pii": s.get("removed_pii", []),
           "mapping": mapping, "value_maps": value_maps,
           "date_format": request.POST.get("date_format", "%Y-%m-%d"), "thousands": request.POST.get("thousands") == "yes",
           "rate_unit": "percent" if request.POST.get("rate_unit") == "percent" else "decimal",
           "align_month_end": request.POST.get("align_month_end") == "yes",
           "exclude_invalid_rows": request.POST.get("exclude_invalid_rows") == "yes"}
    if cfg["date_format"] not in M.DATE_FORMATS:
        raise AppError(400, "INVALID_DATE_FORMAT", "日期格式不在清單中。")
    request.session["map_form"] = {"mapping": mapping, "value_maps": value_maps, "name": name,
                                   **{k: cfg[k] for k in ("date_format", "thousands", "rate_unit", "align_month_end", "exclude_invalid_rows")}}
    return cfg


def _remember_errors(request, e):
    """Session keeps row/column/code only (never values) so the full list can be downloaded with explanations."""
    request.session["map_error"] = {"code": e.code, "errors": e.errors[:50]}
    request.session["map_errors_full"] = [{"row": x.get("row"), "column": x.get("column"), "code": x.get("code")}
                                          for x in (getattr(e, "all_errors", None) or e.errors)[:5000]]


def _import_plain(res):
    """Plain-language summary of what was imported."""
    excl = f"，{res['excluded']:,} 列因錯誤被排除（已標註為部分匯入）。" if res["excluded"] else "，沒有任何列被排除。"
    out = [f"檔案共 {res['total_rows']:,} 列，成功匯入 {res['rows']:,} 列" + excl,
           f"涵蓋 {res['first_month']:%Y-%m} 到 {res['last_month']:%Y-%m}，共 {res['n_months']} 個月；客戶 {res['customers']:,} 位、貸款 {res['loans']:,} 筆。"]
    if res["n_months"] < 2:
        out.append("只有一個月的資料：組合總覽、客群、壓力測試可用；Roll Rate 與 Vintage 需要至少兩個月。")
    out.append("下一步：到「主管摘要」看白話結論，或到「資料品質」確認缺漏情形。")
    return out


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def map_check(request):
    """Dry run: convert with the current settings into a temp dir that is deleted immediately. Nothing is imported.
    Reports, in plain language, how many rows would be imported/excluded and why."""
    import shutil
    import tempfile

    from . import mapping as M
    s = _map_session(request)
    if not s:
        raise AppError(404, "UPLOAD_EXPIRED", "上傳的檔案已過期或不存在，請重新上傳。")
    cfg = _cfg_from_post(request, s, (request.POST.get("name") or "").strip()[:60])
    dry = {**cfg, "exclude_invalid_rows": True}          # see the whole picture, not only the first error
    tmp = Path(tempfile.mkdtemp(dir=settings.STAGING_DIR, prefix="check-"))
    report = {"ok": False, "lines": [], "codes": []}
    try:
        res = M.convert(s["token"], dry, tmp)
        report["ok"] = True
        prods = "、".join(E.PRODUCT_LABELS.get(p, p) for p in res["products"])
        report["lines"] = [f"共 {res['total_rows']:,} 列，其中 {res['rows']:,} 列可以匯入、{res['excluded']:,} 列有問題。",
                           f"涵蓋 {res['first_month']:%Y-%m} 到 {res['last_month']:%Y-%m}（{res['n_months']} 個月），"
                           f"客戶 {res['customers']:,} 位、貸款 {res['loans']:,} 筆，產品：{prods}。"]
        if res["excluded"] and not cfg["exclude_invalid_rows"]:
            report["lines"].append("目前設定下按「轉換並匯入」會整份拒絕（預設不允許部分成功）。請先修正來源資料，或確認可接受後勾選「排除驗證失敗的列」。")
        elif res["excluded"]:
            report["lines"].append(f"已勾選排除錯誤列：匯入後資料集會標註「部分匯入：排除 {res['excluded']:,} 列」。")
        else:
            report["lines"].append("沒有發現錯誤，可以直接按「轉換並匯入」。")
        report["notes"] = res["notes"]
        report["codes"] = [(code, n, *M.explain(code)) for code, n in sorted(res["error_counts"].items(), key=lambda kv: -kv[1])]
        request.session["map_errors_full"] = [{"row": x["row"], "column": x["column"], "code": x["code"]} for x in res["all_errors"]]
    except importer.ImportRejected as e:
        report["lines"] = [f"無法完成檢查：{M.explain(e.code)[0]}。", f"建議：{M.explain(e.code)[1]}"]
        report["codes"] = [(x["code"], 1, *M.explain(x["code"])) for x in e.errors[:20]]
        _remember_errors(request, e)
        request.session.pop("map_error", None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)       # dry-run output never persists
    request.session["map_check"] = report
    audit.record("import.map_checked", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                 meta={"ok": report["ok"], "codes": len(report["codes"])})
    return redirect("/datasets/map#check")


@require_GET
@workspace_view(roles=[ANALYST])          # read limit: the list holds row numbers and codes only, no business data
def map_errors_csv(request):
    """Full error list with plain-language meaning and fix. Row numbers, field names and codes only — never values."""
    from apps.core.csvsafe import write_csv

    from . import mapping as M
    errs = request.session.get("map_errors_full") or []
    if not errs:
        raise AppError(404, "NO_ERRORS", "目前沒有錯誤清單可下載。")
    labels = {f: lab for f, lab, _, _ in M.FIELDS}
    rows = [{"row": e["row"] or "", "field": labels.get(e["column"], e["column"]), "code": e["code"],
             "meaning": M.explain(e["code"])[0], "how_to_fix": M.explain(e["code"])[1]} for e in errs]
    body = write_csv([["# CreditLens 匯入錯誤清單（僅列號／欄位／錯誤碼，不含原始值）— SYNTHETIC DEMO"]],
                     ["row", "field", "code", "meaning", "how_to_fix"], rows)
    audit.record("import.map_errors_downloaded", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                 meta={"rows": len(rows)})
    resp = HttpResponse(body.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="creditlens_import_errors.csv"'
    return resp


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def map_template_save(request):
    """Save the current mapping settings (column names and options only) as a reusable template."""
    from . import mapping as M
    s = _map_session(request)
    if not s:
        raise AppError(404, "UPLOAD_EXPIRED", "上傳的檔案已過期或不存在，請重新上傳。")
    tname = (request.POST.get("template_name") or "").strip()
    if not tname or len(tname) > 60 or any(ord(ch) < 32 for ch in tname):
        raise AppError(400, "INVALID_TEMPLATE_NAME", "範本名稱必填，最長 60 字。")
    cfg = _cfg_from_post(request, s)
    keep = {k: cfg[k] for k in ("mapping", "value_maps", "date_format", "thousands", "rate_unit", "align_month_end")}
    header_names = {c["name"] for c in (s.get("profile") or {}).get("columns", [])}
    # only real column names of the uploaded file (never arbitrary text), short, and free of personal-data patterns
    keep["mapping"] = {k: v for k, v in keep["mapping"].items() if v in header_names and len(v) <= 64 and not M.PII_HEADER.search(v)}
    strings = [tname, *keep["mapping"].values(), *(v for t in keep["value_maps"].values() for v in t.values())]
    if any(M.looks_personal(x) for x in strings):
        raise AppError(400, "TEMPLATE_PII", "範本內容疑似含個資（如電話、Email、身分證），未儲存。")
    if MappingTemplate.objects.filter(workspace_id=request.workspace.pk, name=tname).exists():
        raise AppError(409, "TEMPLATE_EXISTS", "已有同名範本，請換一個名稱。")
    t = MappingTemplate.objects.create(workspace_id=request.workspace.pk, name=tname, config=keep, created_by=str(request.user.pk))
    audit.record("import.map_template_saved", actor=request.user, workspace_id=request.workspace.pk, resource_type="mapping_template",
                 resource_id=str(t.pk))
    return redirect(f"/datasets/map?template={t.pk}")


@require_POST
@workspace_view(roles=[ANALYST], rate="import_step")
def map_template_delete(request, template_id):
    t = get_object_or_404(MappingTemplate, pk=template_id, workspace_id=request.workspace.pk)
    t.delete()
    audit.record("import.map_template_deleted", actor=request.user, workspace_id=request.workspace.pk, resource_type="mapping_template",
                 resource_id=str(template_id))
    return redirect("/datasets/map")


@require_POST
@workspace_view(roles=[ANALYST], rate=None)
def map_cancel(request):
    from . import mapping as M
    s = _map_session(request)
    if s:
        M.discard(s["token"])
    request.session.pop("map_upload", None)
    request.session.pop("map_form", None)
    audit.record("import.map_cancelled", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job")
    return redirect("/datasets")
