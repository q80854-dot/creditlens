import uuid

from django.db import models
from django.utils import timezone

from apps.accounts.models import Workspace
from apps.datasets.models import Dataset


class MetricRun(models.Model):
    """Reproducibility record: dataset version + as_of + metric definition version + validated filter -> result hash."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT)
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT)
    template = models.CharField(max_length=48)
    as_of_date = models.DateField()
    metric_version = models.CharField(max_length=16)
    filter_json = models.JSONField(default=dict)
    result_hash = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField(default=0)
    actor_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "metric_run"
