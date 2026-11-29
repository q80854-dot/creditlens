import re
import time
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.authz import security_view
from apps.accounts.services import rate_hit
from apps.audit import service as audit
from apps.audit.models import AuditEvent
from apps.core.csvsafe import write_csv
from apps.core.errors import AppError

from .detect import RULES, run_detection
from .models import ALERT_TRANSITIONS, SecurityAlert, SecurityEvidence

CONTROLS = [
    ("SEC01", "密碼儲存、登入節流、通用錯誤"), ("SEC02", "MFA、錯誤 OTP、重放、復原碼"), ("SEC03", "Session 輪替、登出、逾時、停權"),
    ("SEC04", "未登入/角色直接呼叫所有路由"), ("SEC05", "跨工作區、RLS、無 context"), ("SEC06", "SQL 模板非法參數/限額/timeout"),
    ("SEC07", "XSS 跳脫、CSP"), ("SEC08", "CSRF、Origin、CORS"), ("SEC09", "不合法 CSV/編碼/類型/檔名"),
    ("SEC10", "超大上傳/超長欄位/列數"), ("SEC11", "匯入 rollback、暫存清理、無原檔下載"), ("SEC12", "匯出權限/跨域/過期/直接下載"),
    ("SEC13", "CSV 公式注入、小群組、互補/差分"), ("SEC14", "秘密掃描、DEBUG、cookie、headers、cache"),
    ("SEC15", "SCA/SAST/容器掃描/SBOM"), ("SEC16", "稽核表不可改刪、控制字元"), ("SEC17", "hash chain 竄改偵測、fail closed"),
    ("SEC18", "負載與速率限制"), ("SEC19", "備份校驗與隔離復原"), ("SEC20", "DB port、loopback、外連、URL fetch"),
    ("SEC21", "合成告警事件出現於資安中心"), ("SEC22", "事故與 AI 攻擊桌上演練"), ("SEC23", "正式 TLS/KMS/企業 MFA（正式門檻）"),
    ("SEC24", "正式滲透測試/DLP/SIEM/WORM/BCP（正式門檻）"), ("SEC25", "XLSX 匯入（P1）"),
    ("DAST", "OWASP ZAP baseline + 主動掃描（本機）"), ("E2E", "Playwright 瀏覽器端到端測試"),
]


def _scoped_events(request):
    if request.auditor_scope:
        return AuditEvent.objects.filter(Q(workspace_id__in=request.auditor_scope) | Q(workspace_id__isnull=True))
    return AuditEvent.objects.none()  # System Admin: no audit-event browsing (counts only via evidence)


@require_GET
@security_view()
def security_view_page(request):
    now = timezone.now()
    since = now - timedelta(hours=24)
    ev = _scoped_events(request).filter(ts_utc__gte=since)
    counts = dict(ev.values_list("action").annotate(n=Count("id")))
    ok_logins, bad_logins = counts.get("auth.login_success", 0), counts.get("auth.login_failed", 0)
    stats = {
        "login_success": ok_logins, "login_failed": bad_logins,
        "login_fail_rate": (bad_logins / (ok_logins + bad_logins)) if (ok_logins + bad_logins) else None,
        "denied": ev.filter(decision="DENY").count(),
        "cross_ws": ev.filter(action="access.denied", reason_code__in=["NOT_MEMBER", "NOT_FOUND"]).count(),
        "exports": counts.get("report.downloaded", 0),
        "import_rejects": counts.get("import.file_rejected", 0) + counts.get("import.failed", 0),
        "rate_limited": counts.get("rate.limited", 0) + counts.get("auth.login_throttled", 0),
    }
    latest = {}
    for e in SecurityEvidence.objects.order_by("control_id", "-executed_at"):
        latest.setdefault(e.control_id, e)
    controls = [(cid, title, latest.get(cid)) for cid, title in CONTROLS]
    # Evidence imported from the development environment carries a provenance prefix; show it once above the table
    provenance = None
    for _, _, e in controls:
        m = e and re.match(r"\[(匯入自開發環境驗證[^\]]*)\]\s*", e.limitations or "")
        if m:
            provenance = m.group(1)
            e.limitations = e.limitations[m.end():]
    last_chain = AuditEvent.objects.filter(action="audit.chain_verified").order_by("-id").first()
    alerts = SecurityAlert.objects.exclude(status="RESOLVED").order_by("-detected_at")[:50]
    if request.auditor_scope:
        alerts = [a for a in alerts if a.workspace_id is None or a.workspace_id in request.auditor_scope]
    summary = {s: sum(1 for _, _, e in controls if (e.status if e else "NOT_RUN") == s) for s in ("PASS", "FAIL", "NOT_RUN", "NA")}
    return render(request, "security/security.html", {"stats": stats, "controls": controls, "provenance": provenance, "last_chain": last_chain, "alerts": alerts,
                                                      "summary": summary, "is_auditor": bool(request.auditor_scope), "rules": RULES,
                                                      "msg": request.session.pop("sec_msg", None)})


@require_POST
@security_view(allow_admin=False)
def verify_chain_view(request):
    res = audit.verify_chain()
    audit.record("audit.chain_verified", actor=request.user, resource_type="audit_event", outcome="SUCCESS" if res["ok"] else "FAILURE",
                 reason_code="" if res["ok"] else "CHAIN_BROKEN", meta={"checked": res["checked"], "broken_at": res["broken_at"]})
    request.session["sec_msg"] = (f"稽核鏈驗證通過：{res['checked']} 筆事件。" if res["ok"]
                                  else f"稽核鏈驗證失敗：第 {res['broken_at']} 筆事件起不一致。")
    return redirect("/security")


@require_POST
@security_view(allow_admin=False)
def detect_view(request):
    created, chain = run_detection()
    audit.record("security.detection_run", actor=request.user, resource_type="security_alert", meta={"created": created})
    request.session["sec_msg"] = f"偵測完成：新增 {created} 則資安告警。"
    return redirect("/security")


@require_POST
@security_view(allow_admin=False)
def alert_transition(request, alert_id):
    a = get_object_or_404(SecurityAlert, pk=alert_id)
    if a.workspace_id is not None and a.workspace_id not in request.auditor_scope:
        raise AppError(404, "NOT_FOUND")
    new, reason = request.POST.get("status"), (request.POST.get("reason") or "").strip()
    if new not in ALERT_TRANSITIONS.get(a.status, set()):
        raise AppError(409, "INVALID_TRANSITION", "不允許的狀態轉換。")
    if not 5 <= len(reason) <= 300:
        raise AppError(400, "REASON_REQUIRED", "處理說明必填（5–300 字）。")
    old = a.status
    a.status, a.owner_id, a.last_reason, a.updated_at = new, str(request.user.pk), reason, timezone.now()
    a.save()
    audit.record("security_alert.transition", actor=request.user, resource_type="security_alert", resource_id=str(a.pk),
                 meta={"old": old, "new": new})
    return redirect("/security")


@require_GET
@security_view(allow_admin=False)
def audit_events(request):
    qs = _scoped_events(request).order_by("-id")
    action, decision = request.GET.get("action"), request.GET.get("decision")
    if action and len(action) <= 64:
        qs = qs.filter(action=action)
    if decision in ("ALLOW", "DENY"):
        qs = qs.filter(decision=decision)
    try:
        page = max(1, min(int(request.GET.get("page", 1)), 1000))
    except ValueError:
        page = 1
    events = list(qs[(page - 1) * 100: page * 100])
    actions = sorted(set(_scoped_events(request).values_list("action", flat=True).distinct()[:200]))
    return render(request, "security/audit.html", {"events": events, "page": page, "actions": actions, "action": action, "decision": decision})


@require_POST
@security_view(allow_admin=False)
def audit_summary_export(request):
    """Export = sensitive: fresh re-authentication + reason (5–200), like report downloads."""
    if time.time() - request.session.get("reauth_at", 0) > settings.REAUTH_SECONDS:
        return redirect("/reauth?next=/security")
    reason = (request.POST.get("reason") or "").strip()
    if not 5 <= len(reason) <= 200:
        raise AppError(400, "REASON_REQUIRED", "匯出理由必填（5–200 字）。")
    ok, retry = rate_hit("export", str(request.user.pk))
    if not ok:
        raise AppError(429, "RATE_LIMIT_EXPORT", "匯出次數已達上限。", retry_after=retry)
    since = timezone.now() - timedelta(days=30)
    rows = list(_scoped_events(request).filter(ts_utc__gte=since)
                .annotate(day=TruncDate("ts_utc")).values("day", "action", "decision", "outcome").annotate(n=Count("id"))
                .order_by("day", "action"))
    body = write_csv([["# CreditLens 稽核摘要（僅計數，無個資/原始參數）— SYNTHETIC DEMO"],
                      [f"# exported_by={request.user.pk}", f"exported_at_utc={timezone.now().isoformat(timespec='seconds')}"]],
                     ["day", "action", "decision", "outcome", "n"], rows)
    audit.record("audit.summary_exported", actor=request.user, resource_type="audit_event", meta={"rows": len(rows), "reason": reason})
    resp = HttpResponse(body.encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="creditlens_audit_summary.csv"'
    return resp
