import csv
import io

from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.authz import ANALYST, BUSINESS_ROLES, REVIEWER, workspace_view
from apps.accounts.services import rate_hit
from apps.analytics import engine as E
from apps.analytics.views import empty
from apps.audit import service as audit
from apps.core.errors import AppError, error_response
from apps.datasets.context import current_dataset

from . import service
from .models import Report


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def reports_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "報表")
    reports = Report.objects.filter(workspace_id=request.workspace.pk).select_related("dataset").order_by("-created_at")[:100]
    return render(request, "reports/reports.html", {"reports": reports, "types": service.REPORT_TYPES.items(), "ds": ctx.dataset,
                                                    "months": ctx.months, "products": [(p, E.PRODUCT_LABELS[p]) for p in E.PRODUCTS],
                                                    "dimensions": [(k, v[0]) for k, v in E.GROUP_EXPRS.items()],
                                                    "now": timezone.now(), "role": request.membership.role})


@require_POST
@workspace_view(roles=[ANALYST, REVIEWER], rate="report_create")
def report_create(request):
    ctx = current_dataset(request)
    rtype = request.POST.get("report_type")
    title = (request.POST.get("title") or "").strip()[:120] or service.REPORT_TYPES.get(rtype, "報表")
    raw = {k: request.POST.get(k) for k in ("as_of", "product", "dimension", "obs_month", "income_shock", "rate_shock")}
    rep = service.build(ctx, rtype, raw, request.user, title)
    audit.record("report.created", actor=request.user, workspace_id=request.workspace.pk, resource_type="report", resource_id=str(rep.pk),
                 meta={"type": rtype, "rows": rep.row_count, "suppressed": rep.suppressed_cells})
    return redirect(f"/reports/{rep.pk}")


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def report_detail(request, report_id):
    rep = get_object_or_404(Report.objects.select_related("dataset", "metric_run"), pk=report_id, workspace_id=request.workspace.pk)
    rows = list(csv.reader(io.StringIO(rep.content)))
    return render(request, "reports/detail.html", {"rep": rep, "header": rows[0] if rows else [], "rows": rows[1:201],
                                                   "role": request.membership.role, "expired": rep.expires_at <= timezone.now(),
                                                   "self_created": rep.created_by == str(request.user.pk)})


@require_POST
@workspace_view(roles=[REVIEWER])
def report_approve(request, report_id):
    rep = get_object_or_404(Report, pk=report_id, workspace_id=request.workspace.pk)
    if rep.status != "DRAFT":
        raise AppError(409, "NOT_DRAFT", "僅草稿可核准。")
    if rep.created_by == str(request.user.pk):
        raise AppError(403, "SELF_APPROVAL_FORBIDDEN", "不可核准自己建立的報表。")
    rep.status, rep.approved_by, rep.approved_at = "APPROVED", str(request.user.pk), timezone.now()
    rep.save(update_fields=["status", "approved_by", "approved_at"])
    audit.record("report.approved", actor=request.user, workspace_id=request.workspace.pk, resource_type="report", resource_id=str(rep.pk))
    return redirect(f"/reports/{rep.pk}")


@require_http_methods(["POST"])
@workspace_view(roles=[REVIEWER], rate=None, reauth=True)
def report_download(request, report_id):
    """Re-authorised on every call; approved + unexpired only; reason required; rate-limited; audited (fail closed)."""
    rep = get_object_or_404(Report.objects.select_related("dataset", "metric_run"), pk=report_id, workspace_id=request.workspace.pk)
    reason = (request.POST.get("reason") or "").strip()
    if rep.status != "APPROVED":
        raise AppError(409, "NOT_APPROVED", "報表尚未核准，不可匯出。")
    if rep.expires_at <= timezone.now():
        raise AppError(404, "REPORT_EXPIRED", "報表已過期。")
    if not 5 <= len(reason) <= 200:
        raise AppError(400, "REASON_REQUIRED", "匯出理由必填（5–200 字）。")
    ok, retry = rate_hit("export", str(request.user.pk))
    if not ok:
        audit.record("report.export_rate_limited", actor=request.user, workspace_id=request.workspace.pk, resource_type="report",
                     resource_id=str(rep.pk), decision="DENY", outcome="FAILURE", reason_code="RATE_LIMIT_EXPORT")
        # returned (not raised) so the transaction commits and the denial stays in the audit log for detection rules
        return error_response(request, 429, "RATE_LIMIT_EXPORT", "匯出次數已達上限，請稍後再試。", retry)
    body = service.export_text(rep, request.user)
    Report.objects.filter(pk=rep.pk).update(download_count=F("download_count") + 1)
    audit.record("report.downloaded", actor=request.user, workspace_id=request.workspace.pk, resource_type="report", resource_id=str(rep.pk),
                 meta={"rows": rep.row_count, "type": rep.report_type, "reason": reason, "content_sha256": rep.content_hash[:16]})
    resp = HttpResponse(body.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="creditlens_report_{str(rep.pk)[:8]}.csv"'
    return resp
