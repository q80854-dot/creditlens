import uuid

from apps.analytics.engine import DatasetCtx
from apps.core.errors import AppError

from .models import Dataset


def current_dataset(request, required=True):
    """Dataset chosen in session, re-validated against the workspace on every request (RLS also applies)."""
    qs = Dataset.objects.filter(workspace_id=request.workspace.pk, status="PUBLISHED")
    ds = None
    sel = request.session.get("dataset_id")
    if sel:
        try:
            ds = qs.filter(pk=uuid.UUID(sel)).first()
        except ValueError:
            ds = None
    if ds is None:
        ds = qs.order_by("-created_at").first()
    if ds is None and required:
        raise AppError(404, "NO_DATASET", "此工作區尚無已發布的資料版本，請先匯入合成資料。")
    request.dataset = ds
    return DatasetCtx.of(ds) if ds else None
