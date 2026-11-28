"""Security alert detection over audit events. Alert content holds counts only."""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.audit.service import verify_chain

from .models import SecurityAlert, SecurityEvidence

RULES = {
    "LOGIN_FAILURE_BURST": {"desc": "5 分鐘內登入失敗 ≥ 5 次", "severity": "HIGH", "window": 5, "threshold": 5},
    "CROSS_WORKSPACE_DENIES": {"desc": "10 分鐘內同一帳號越權/跨工作區拒絕 ≥ 5 次", "severity": "HIGH", "window": 10, "threshold": 5},
    "EXPORT_VOLUME": {"desc": "1 小時內同一帳號匯出 ≥ 5 次或觸發匯出限額", "severity": "MEDIUM", "window": 60, "threshold": 5},
    "AUDIT_CHAIN_BROKEN": {"desc": "稽核 hash chain 驗證失敗", "severity": "CRITICAL", "window": 0, "threshold": 1},
    "SECURITY_SCAN_FAIL": {"desc": "依賴/SAST/秘密掃描結果 FAIL", "severity": "HIGH", "window": 0, "threshold": 1},
    "BACKUP_RESTORE_FAIL": {"desc": "備份/復原測試失敗", "severity": "HIGH", "window": 0, "threshold": 1},
}
DUE = {"CRITICAL": 4, "HIGH": 24, "MEDIUM": 72}


def _raise(kind, dedupe, count, start, end, ws=None):
    r = RULES[kind]
    try:
        with transaction.atomic():
            SecurityAlert.objects.create(kind=kind, severity=r["severity"], dedupe_key=dedupe[:120], event_count=count,
                                         window_start=start, window_end=end, workspace_id=ws,
                                         due_at=timezone.now() + timedelta(hours=DUE[r["severity"]]))
            return 1
    except IntegrityError:
        return 0


def _bucket(ts, minutes):
    return int(ts.timestamp() // (minutes * 60))


def run_detection(lookback_hours=24):
    now = timezone.now()
    since = now - timedelta(hours=lookback_hours)
    created = 0
    ev = AuditEvent.objects.filter(ts_utc__gte=since)

    w = RULES["LOGIN_FAILURE_BURST"]["window"]
    buckets = {}
    for ts in ev.filter(action="auth.login_failed").values_list("ts_utc", flat=True):
        buckets.setdefault(_bucket(ts, w), []).append(ts)
    for b, tss in buckets.items():
        if len(tss) >= RULES["LOGIN_FAILURE_BURST"]["threshold"]:
            created += _raise("LOGIN_FAILURE_BURST", f"LOGIN_FAILURE_BURST:{b}", len(tss), min(tss), max(tss))

    w = RULES["CROSS_WORKSPACE_DENIES"]["window"]
    buckets = {}
    for actor, ws, ts in ev.filter(action="access.denied", reason_code__in=["NOT_MEMBER", "NOT_FOUND", "ROLE_FORBIDDEN"]) \
            .exclude(actor_id="anonymous").values_list("actor_id", "workspace_id", "ts_utc"):
        buckets.setdefault((actor, _bucket(ts, w)), []).append((ts, ws))
    for (actor, b), items in buckets.items():
        if len(items) >= RULES["CROSS_WORKSPACE_DENIES"]["threshold"]:
            created += _raise("CROSS_WORKSPACE_DENIES", f"CROSS_WS:{actor}:{b}", len(items), min(i[0] for i in items),
                              max(i[0] for i in items), items[-1][1])

    for row in ev.filter(action="report.downloaded").values("actor_id").annotate(n=Count("id")):
        if row["n"] >= RULES["EXPORT_VOLUME"]["threshold"]:
            created += _raise("EXPORT_VOLUME", f"EXPORT:{row['actor_id']}:{_bucket(now, 60)}", row["n"], since, now)
    for e in ev.filter(action="report.export_rate_limited"):
        created += _raise("EXPORT_VOLUME", f"EXPORT_LIMIT:{e.actor_id}:{_bucket(e.ts_utc, 60)}", 1, e.ts_utc, e.ts_utc, e.workspace_id)

    chain = verify_chain()
    if not chain["ok"]:
        created += _raise("AUDIT_CHAIN_BROKEN", f"CHAIN:{chain['broken_at']}", 1, now, now)
    for ctrl, kind in (("SEC15", "SECURITY_SCAN_FAIL"), ("SEC14", "SECURITY_SCAN_FAIL"), ("SEC19", "BACKUP_RESTORE_FAIL")):
        last = SecurityEvidence.objects.filter(control_id=ctrl).order_by("-executed_at").first()
        if last and last.status == "FAIL":
            created += _raise(kind, f"{kind}:{last.pk}", 1, last.executed_at, last.executed_at)
    return created, chain
