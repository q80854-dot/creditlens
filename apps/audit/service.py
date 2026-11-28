"""Audit writer with SHA-256 hash chain.

- Serialised by a transaction-scoped advisory lock => no forks under concurrency.
- Called inside the caller's transaction for sensitive changes => if the audit insert fails the
  whole change rolls back (fail closed).
"""
import hashlib
import json
import re
from datetime import datetime, timezone

from django.db import connection, transaction

from apps.core.logging import safe_text
from apps.core.middleware import current_request_id

from .models import AuditEvent

GENESIS = "0" * 64
LOCK_KEY = 727_001
_FORBIDDEN_META_KEYS = re.compile(r"pass|otp|token|secret|session|cookie|income|balance|customer_key|loan_key|sql", re.I)
_SAFE_ID = re.compile(r"[^A-Za-z0-9_.:\-]")


class AuditWriteError(Exception):
    pass


def _clean(value, maxlen=64) -> str:
    return _SAFE_ID.sub("_", safe_text(value or ""))[:maxlen]


def _sanitize_meta(meta: dict | None) -> dict:
    out = {}
    for k, v in (meta or {}).items():
        k = _clean(k, 40)
        if _FORBIDDEN_META_KEYS.search(k):
            continue
        if isinstance(v, bool) or v is None or isinstance(v, int | float):
            out[k] = v
        elif isinstance(v, list | tuple):
            out[k] = [_clean(x, 40) for x in list(v)[:20]]
        else:
            out[k] = safe_text(v)[:120]
    return out


def canonical(fields: dict) -> str:
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def compute_hash(fields: dict) -> str:
    return hashlib.sha256(canonical(fields).encode()).hexdigest()


def _hash_fields(ev: AuditEvent) -> dict:
    return {
        "ts_utc": ev.ts_utc.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        "actor_id": ev.actor_id,
        "workspace_id": str(ev.workspace_id) if ev.workspace_id else None,
        "action": ev.action,
        "resource_type": ev.resource_type,
        "resource_id": ev.resource_id,
        "decision": ev.decision,
        "outcome": ev.outcome,
        "request_id": ev.request_id,
        "reason_code": ev.reason_code,
        "meta": ev.meta,
        "prev_hash": ev.prev_hash,
    }


def actor_of(user) -> str:
    if user is None or not getattr(user, "is_authenticated", False):
        return "anonymous"
    return str(user.pk)


def record(action: str, *, actor="anonymous", workspace_id=None, resource_type="", resource_id="",
           decision="ALLOW", outcome="SUCCESS", reason_code="", meta=None) -> AuditEvent:
    if not isinstance(actor, str):
        actor = actor_of(actor)
    try:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK_KEY])
            last = AuditEvent.objects.order_by("-id").values_list("event_hash", flat=True).first()
            ev = AuditEvent(
                ts_utc=datetime.now(timezone.utc),
                actor_id=_clean(actor),
                workspace_id=workspace_id,
                action=_clean(action),
                resource_type=_clean(resource_type, 48),
                resource_id=_clean(resource_id),
                decision=decision,
                outcome=outcome,
                request_id=_clean(current_request_id(), 32),
                reason_code=_clean(reason_code),
                meta=_sanitize_meta(meta),
                prev_hash=last or GENESIS,
            )
            ev.event_hash = compute_hash(_hash_fields(ev))
            ev.save(force_insert=True)
            return ev
    except Exception as exc:  # noqa: BLE001 - convert to explicit fail-closed error
        raise AuditWriteError("audit write failed") from exc


def verify_chain(limit: int | None = None) -> dict:
    """Recompute every hash; returns first broken event id if any."""
    prev = GENESIS
    checked = 0
    qs = AuditEvent.objects.order_by("id")
    for ev in qs.iterator(chunk_size=2000):
        if ev.prev_hash != prev or compute_hash(_hash_fields(ev)) != ev.event_hash:
            return {"ok": False, "checked": checked, "broken_at": ev.id}
        prev = ev.event_hash
        checked += 1
        if limit and checked >= limit:
            break
    return {"ok": True, "checked": checked, "broken_at": None}
