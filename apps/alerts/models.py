import uuid

from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.analytics.models import MetricRun
from apps.datasets.models import Dataset

STATUSES = [("OPEN", "OPEN"), ("INVESTIGATING", "INVESTIGATING"), ("RESOLVED", "RESOLVED"), ("DISMISSED", "DISMISSED")]
TRANSITIONS = {"OPEN": {"INVESTIGATING", "DISMISSED"}, "INVESTIGATING": {"RESOLVED", "DISMISSED"}, "RESOLVED": set(), "DISMISSED": set()}


class Alert(models.Model):
    """Group-level (never individual) early-warning event."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)
    metric_run = models.ForeignKey(MetricRun, on_delete=models.PROTECT)
    rule_id = models.CharField(max_length=8)
    group_key = models.CharField(max_length=120)
    rule_version = models.CharField(max_length=16)
    observation_month = models.DateField()
    severity = models.CharField(max_length=8)
    evidence_json = models.JSONField()
    status = models.CharField(max_length=16, choices=STATUSES, default="OPEN")
    reviewer_id = models.CharField(max_length=64, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True)
    review_reason = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "alert"
        constraints = [models.UniqueConstraint(fields=["dataset", "group_key", "rule_version", "observation_month"], name="uniq_alert")]
