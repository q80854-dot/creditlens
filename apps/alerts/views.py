from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.authz import BUSINESS_ROLES, REVIEWER, workspace_view
from apps.analytics.views import empty
from apps.audit import service as audit
from apps.core.errors import AppError
from apps.datasets.context import current_dataset

from . import rules
from .models import STATUSES, TRANSITIONS, Alert


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def alerts_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "早期預警")
    status = request.GET.get("status")
    qs = Alert.objects.filter(workspace_id=request.workspace.pk, dataset=ctx.dataset).order_by("-observation_month", "rule_id", "group_key")
    if status in dict(STATUSES):
        qs = qs.filter(status=status)
    from apps.analytics.models import MetricRun
    last_run = (MetricRun.objects.filter(workspace_id=request.workspace.pk, dataset=ctx.dataset, template="alert_rules")
                .order_by("-created_at").first())
    return render(request, "alerts/alerts.html", {"alerts": qs[:200], "ds": ctx.dataset, "ruleset": rules.RULESET, "last_run": last_run,
                                                  "statuses": STATUSES, "status": status, "msg": request.session.pop("alert_msg", None)})


@require_POST
@workspace_view(roles=BUSINESS_ROLES)
def alerts_run(request):
    ctx = current_dataset(request)
    run, found, created = rules.evaluate(ctx, request.user)
    request.session["alert_msg"] = f"規則 {rules.RULESET['version']} 評估完成：符合條件 {found} 項，新增 {created} 項（重複事件不重複建立）。"
    return redirect("/alerts")


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def alert_detail(request, alert_id):
    a = get_object_or_404(Alert, pk=alert_id, workspace_id=request.workspace.pk)
    _, product, group = (a.group_key.split("|") + ["", ""])[:3]
    links, chart = [], None
    if a.rule_id in ("A1", "A2"):
        from apps.analytics import insights as I
        from apps.analytics.engine import DatasetCtx
        from apps.core.charts import line_chart
        hist = I.group_history(DatasetCtx.of(a.dataset), product, group)
        chart = line_chart([h["month"].strftime("%Y-%m") for h in hist],
                           [(f"{product} {group}", [float(h["rate"]) if h["rate"] is not None else None for h in hist])],
                           title="此群組逐月 30+ DPD 件數比率（n<30 不繪點）")
        links = [("Vintage 曲線", f"/analytics/vintage?product={product}"),
                 ("撥款季別分群", f"/analytics/segments?dimension=cohort_quarter&product={product}"),
                 ("Roll Rate", f"/analytics/roll-rate?product={product}")]
    elif a.rule_id == "A3":
        links = [("資料品質", "/analytics/quality")]
    elif a.rule_id == "A4":
        links = [("Roll Rate", f"/analytics/roll-rate?product={product}&obs_month={a.evidence_json.get('from_month', '')}")]
    return render(request, "alerts/detail.html", {"a": a, "next_states": sorted(TRANSITIONS[a.status]), "links": links, "chart": chart,
                                                  "can_review": request.membership.role == REVIEWER, "ruleset": rules.RULESET})


@require_POST
@workspace_view(roles=[REVIEWER])
def alert_transition(request, alert_id):
    a = get_object_or_404(Alert.objects.select_for_update(), pk=alert_id, workspace_id=request.workspace.pk)
    new = request.POST.get("status")
    reason = (request.POST.get("reason") or "").strip()
    if new not in TRANSITIONS[a.status]:
        raise AppError(409, "INVALID_TRANSITION", "不允許的狀態轉換。")
    if len(reason) < 5 or len(reason) > 300:
        raise AppError(400, "REASON_REQUIRED", "覆核理由必填（5–300 字）。")
    old = a.status
    a.status, a.reviewer_id, a.reviewed_at, a.review_reason = new, str(request.user.pk), timezone.now(), reason
    a.save(update_fields=["status", "reviewer_id", "reviewed_at", "review_reason"])
    audit.record("alert.transition", actor=request.user, workspace_id=request.workspace.pk, resource_type="alert", resource_id=str(a.pk),
                 meta={"old": old, "new": new, "reason_given": True})
    return redirect(f"/alerts/{a.pk}")
