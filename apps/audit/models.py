from django.db import models


class AuditEvent(models.Model):
    """Append-only audit log. Runtime DB role has INSERT/SELECT only; UPDATE/DELETE/TRUNCATE are
    revoked and additionally blocked by triggers (see migration 0002). Hash chain detects (but
    cannot prevent) tampering by a DB superuser who rebuilds the chain."""

    id = models.BigAutoField(primary_key=True)
    ts_utc = models.DateTimeField()
    actor_id = models.CharField(max_length=64)  # opaque user UUID or "anonymous"/"system"
    workspace_id = models.UUIDField(null=True)
    action = models.CharField(max_length=64)
    resource_type = models.CharField(max_length=48)
    resource_id = models.CharField(max_length=64, blank=True, default="")
    decision = models.CharField(max_length=8)  # ALLOW | DENY
    outcome = models.CharField(max_length=8)  # SUCCESS | FAILURE
    request_id = models.CharField(max_length=32)
    reason_code = models.CharField(max_length=64, blank=True, default="")
    meta = models.JSONField(default=dict)  # parameter ranges / counts only, never raw values
    prev_hash = models.CharField(max_length=64)
    event_hash = models.CharField(max_length=64, unique=True)

    class Meta:
        db_table = "audit_event"
        indexes = [
            models.Index(fields=["ts_utc"], name="audit_ts_idx"),
            models.Index(fields=["workspace_id", "ts_utc"], name="audit_ws_ts_idx"),
            models.Index(fields=["action", "ts_utc"], name="audit_action_ts_idx"),
        ]
