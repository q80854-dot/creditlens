from django.db import models
from django.utils import timezone

EVIDENCE_STATUS = [("PASS", "PASS"), ("FAIL", "FAIL"), ("NOT_RUN", "NOT_RUN"), ("NA", "NA")]


class SecurityEvidence(models.Model):
    control_id = models.CharField(max_length=16)
    title = models.CharField(max_length=120, default="")
    status = models.CharField(max_length=8, choices=EVIDENCE_STATUS)
    executed_at = models.DateTimeField()
    tool_version = models.CharField(max_length=120, blank=True, default="")
    command = models.CharField(max_length=300, blank=True, default="")
    exit_code = models.IntegerField(null=True)
    sanitized_artifact_path = models.CharField(max_length=200, blank=True, default="")
    checksum = models.CharField(max_length=64, blank=True, default="")
    limitations = models.TextField(blank=True, default="")
    commit = models.CharField(max_length=40, blank=True, default="")

    class Meta:
        db_table = "security_evidence"
        indexes = [models.Index(fields=["control_id", "executed_at"], name="evidence_ctrl_ts_idx")]


ALERT_STATUSES = ["OPEN", "TRIAGE", "CONTAINED", "RESOLVED"]
ALERT_TRANSITIONS = {"OPEN": {"TRIAGE"}, "TRIAGE": {"CONTAINED", "RESOLVED"}, "CONTAINED": {"RESOLVED"}, "RESOLVED": set()}


class SecurityAlert(models.Model):
    """Detected from audit events; contains counts only (no data in alert content)."""

    kind = models.CharField(max_length=40)
    severity = models.CharField(max_length=8)
    status = models.CharField(max_length=12, default="OPEN")
    workspace_id = models.UUIDField(null=True)
    dedupe_key = models.CharField(max_length=120, unique=True)
    event_count = models.PositiveIntegerField()
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    owner_id = models.CharField(max_length=64, blank=True, default="")
    due_at = models.DateTimeField(null=True)
    last_reason = models.CharField(max_length=300, blank=True, default="")
    detected_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "security_alert"
