import uuid

from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.analytics.models import MetricRun
from apps.datasets.models import Dataset


class Report(models.Model):
    """Aggregate-only report. Content is generated server-side and stored in the DB (never as a
    web-served file). Download re-checks authorization every time."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)
    metric_run = models.ForeignKey(MetricRun, on_delete=models.PROTECT)
    report_type = models.CharField(max_length=32)
    title = models.CharField(max_length=120)
    status = models.CharField(max_length=12, default="DRAFT")  # DRAFT | APPROVED | REJECTED
    created_by = models.CharField(max_length=64)
    approved_by = models.CharField(max_length=64, blank=True, default="")
    approved_at = models.DateTimeField(null=True)
    content = models.TextField()
    content_hash = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField()
    suppressed_cells = models.PositiveIntegerField(default=0)
    params = models.JSONField(default=dict)
    download_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "report"
