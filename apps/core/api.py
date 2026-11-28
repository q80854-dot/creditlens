"""Same-origin JSON API (/api/v1). Session auth + the same service-layer authorization as the UI.
GET endpoints are read-only. Errors: {code, message, request_id}."""
from django.core.serializers.json import DjangoJSONEncoder
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from apps.accounts.authz import BUSINESS_ROLES, security_view, workspace_view
from apps.alerts.models import Alert
from apps.analytics import engine as E
from apps.analytics.views import _audit_query
from apps.core.errors import error_response
from apps.datasets.context import current_dataset
from apps.datasets.models import ImportJob
from apps.reports.models import Report
from apps.security.models import SecurityEvidence


def ok(request, data):
    return JsonResponse({"data": data, "request_id": request.request_id,
                         "dataset": {"id": str(request.dataset.pk), "version": request.dataset.version, "sha256": request.dataset.sha256,
                                     "as_of": str(request.dataset.as_of_date), "source_type": "SYNTHETIC"} if getattr(request, "dataset", None) else None,
                         "metric_version": E.METRIC_VERSION}, encoder=DjangoJSONEncoder, json_dumps_params={"ensure_ascii": False})


def _ctx(request):
    ctx = current_dataset(request, required=False)
    return ctx


def _need(request):
    return error_response(request, 404, "NO_DATASET", "此工作區尚無已發布的資料版本。")


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_portfolio(request):
    ctx = _ctx(request)
    if not ctx:
        return _need(request)
    rows, p = E.portfolio(ctx, request.GET.get("product") or "ALL", request.GET.get("as_of"))
    _audit_query(request, "portfolio_monthly", p)
    return ok(request, rows)


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_segments(request):
    ctx = _ctx(request)
    if not ctx:
        return _need(request)
    res, p = E.segments(ctx, request.GET.get("dimension") or "product", request.GET.get("product") or "ALL", request.GET.get("as_of"))
    _audit_query(request, "group_event_rate", p)
    return ok(request, res)


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_vintage(request):
    ctx = _ctx(request)
    if not ctx:
        return _need(request)
    rows, p = E.vintage(ctx, request.GET.get("product") or "ALL", request.GET.get("as_of"))
    _audit_query(request, "vintage_by_cohort", p)
    for r in rows:
        if r["suppressed_cum"]:
            r["cum_known"] = r["cum_events"] = None
        if r["suppressed_cur"]:
            r["open_known"] = r["cur30"] = None
    return ok(request, rows)


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_roll_rate(request):
    ctx = _ctx(request)
    if not ctx:
        return _need(request)
    res, p = E.roll_rate(ctx, request.GET.get("obs_month"), request.GET.get("product") or "ALL")
    _audit_query(request, "roll_rate", p)
    for m in res["matrix"]:
        if m["suppressed"]:
            m["total"] = None   # same suppression as the UI ("<30")
    if res["cure"]["suppressed"]:
        res["cure"].update(cured=None, denominator=None)
    return ok(request, res)


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_stress(request):
    ctx = _ctx(request)
    if not ctx:
        return _need(request)
    rows, p = E.dbr_stress(ctx, request.GET.get("income_shock") or "0", request.GET.get("rate_shock") or "0", request.GET.get("as_of"))
    _audit_query(request, "dbr_stress", p)
    return ok(request, rows)


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_sql_templates(request):
    return ok(request, [{"name": t.name, "title": t.title, "params": t.params, "description": t.description} for t in E.TEMPLATES.values()])


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_imports(request):
    jobs = ImportJob.objects.filter(workspace_id=request.workspace.pk).order_by("-started_at")[:50]
    return ok(request, [{"id": str(j.pk), "status": j.status, "received_rows": j.received_rows, "accepted_rows": j.accepted_rows,
                         "safe_error_codes": j.safe_error_codes, "input_hash": j.input_hash, "started_at": j.started_at} for j in jobs])


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_alerts(request):
    qs = Alert.objects.filter(workspace_id=request.workspace.pk).order_by("-observation_month")[:200]
    return ok(request, [{"id": str(a.pk), "rule_id": a.rule_id, "group_key": a.group_key, "observation_month": a.observation_month,
                         "severity": a.severity, "status": a.status, "evidence": a.evidence_json} for a in qs])


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def api_reports(request):
    qs = Report.objects.filter(workspace_id=request.workspace.pk).order_by("-created_at")[:100]
    return ok(request, [{"id": str(r.pk), "type": r.report_type, "status": r.status, "rows": r.row_count, "content_sha256": r.content_hash,
                         "expires_at": r.expires_at} for r in qs])


@require_GET
@security_view()
def api_security_evidence(request):
    qs = SecurityEvidence.objects.order_by("-executed_at")[:200]
    return JsonResponse({"data": [{"control_id": e.control_id, "status": e.status, "executed_at": e.executed_at, "tool_version": e.tool_version,
                                   "artifact": e.sanitized_artifact_path, "checksum": e.checksum, "limitations": e.limitations} for e in qs],
                         "request_id": request.request_id}, encoder=DjangoJSONEncoder, json_dumps_params={"ensure_ascii": False})
