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
from .models import Dataset, ImportJob
from .schemas import KIND_LABELS, KINDS, SCHEMAS, header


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
            if r["metric"] == "missing_month_after_open":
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
        raise AppError(413, "FILE_TOO_LARGE", "檔案超過 25 MiB 上限。")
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
        raise AppError(413, "FILE_TOO_LARGE", "檔案超過 25 MiB 上限。")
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
        removed = M.strip_pii(token, enc)   # data minimisation: personal-data columns deleted from the temp file now
        M.inspect(token, "utf-8-sig")       # defensive re-check + encoding/structure validation
    except importer.ImportRejected as e:
        M.discard(token)       # nothing kept
        request.session["map_error"] = {"code": e.code, "errors": e.errors[:50]}
        audit.record("import.map_rejected", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                     outcome="FAILURE", reason_code=e.code)
        return redirect("/datasets/map")
    request.session["map_upload"] = {"token": token, "encoding": "utf-8-sig", "orig_encoding": enc, "removed_pii": removed,
                                     "ws": str(request.workspace.pk), "ts": time.time()}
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
        try:
            profile = M.inspect(s["token"], s["encoding"])
        except importer.ImportRejected as e:
            M.discard(s["token"])
            request.session.pop("map_upload", None)
            err = {"code": e.code, "errors": e.errors[:50]}
            s = None
    posted = request.session.pop("map_form", None)
    return render(request, "datasets/map.html", {
        "s": s, "profile": profile, "error": err, "fields": M.FIELDS, "encodings": M.ENCODINGS.items(),
        "date_formats": M.DATE_FORMATS.items(), "value_maps": (posted or {}).get("value_maps") or M.DEFAULT_VALUE_MAPS,
        "posted": posted, "expires_min": int((M.TTL_SECONDS - (time.time() - s["ts"])) / 60) if s else None})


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
    out = Path(settings.STAGING_DIR) / f"conv-{uuid.uuid4().hex}"
    try:
        res = M.convert(s["token"], cfg, out)
        ds = importer.import_directory(request.workspace.pk, name, res["paths"], request.user, transformations=res["notes"],
                                       rejected_rows=res["excluded"])
    except importer.ImportRejected as e:
        request.session["map_error"] = {"code": e.code, "errors": e.errors[:50]}
        audit.record("import.map_rejected", actor=request.user, workspace_id=request.workspace.pk, resource_type="import_job",
                     outcome="FAILURE", reason_code=e.code, meta={"errors": len(e.errors)})
        return redirect("/datasets/map")
    finally:
        shutil.rmtree(out, ignore_errors=True)   # converted CSVs never persist
    M.discard(s["token"])                          # uploaded file deleted after successful conversion
    request.session.pop("map_upload", None)
    request.session.pop("map_form", None)
    request.session["dataset_id"] = str(ds.pk)
    request.session["map_done"] = {"rows": res["rows"], "excluded": res["excluded"], "notes": res["notes"], "dataset": f"{ds.name} v{ds.version}"}
    audit.record("import.map_converted", actor=request.user, workspace_id=request.workspace.pk, resource_type="dataset",
                 resource_id=str(ds.pk), meta={"rows": res["rows"], "excluded": res["excluded"]})
    return redirect("/datasets")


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
