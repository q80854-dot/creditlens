#!/usr/bin/env python
"""Latency of every approved analytics template on an existing TEST-DB dataset (by name), with the normal 5 s
statement timeout and read-only role. Timeouts are recorded, not hidden. Usage: python scripts/latency_on_dataset.py NAME [runs]"""
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_test")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import django  # noqa: E402

django.setup()
from django.conf import settings  # noqa: E402

from apps.accounts.models import Workspace  # noqa: E402
from apps.analytics import engine as E  # noqa: E402
from apps.core.db import workspace_context  # noqa: E402
from apps.datasets.models import Dataset  # noqa: E402

WORKSPACE_PREFIX = os.environ.get("SCALE_WORKSPACE_PREFIX", "scale-100000")
TEMPLATES = [("portfolio_monthly", {}), ("dpd_by_product", {}), ("vintage_by_cohort", {}), ("roll_rate", {}),
             ("group_event_rate", {"dimension": "history_band"}), ("group_event_rate", {"dimension": "cohort_quarter"}), ("data_quality", {}),
             ("dbr_stress", {"income_shock": "30", "rate_shock": "200"}), ("ltv_utilization", {}), ("first_payment_default", {})]


def main(name, runs=5):
    ws = Workspace.objects.filter(name__startswith=WORKSPACE_PREFIX).order_by("-created_at").first()
    with workspace_context(ws.pk):
        ds = Dataset.objects.filter(name=name).order_by("-created_at").first()
        ctx = E.DatasetCtx.of(ds)
        res = {"dataset": name, "row_count": ds.row_count, "statement_timeout": E.STATEMENT_TIMEOUT, "runs": runs, "latency": {}}
        for tpl, params in TEMPLATES:
            key = tpl + ("" if not params.get("dimension") else ":" + params["dimension"])
            xs = []
            try:
                for _ in range(runs):
                    t = time.monotonic()
                    E.execute(ctx, tpl, params)
                    xs.append((time.monotonic() - t) * 1000)
            except Exception as e:  # noqa: BLE001 - record timeouts instead of hiding them
                res["latency"][key] = {"error": type(e).__name__, "code": getattr(e, "code", ""), "completed_runs": len(xs)}
                continue
            xs.sort()
            res["latency"][key] = {"p50_ms": round(statistics.median(xs), 1), "max_ms": round(xs[-1], 1)}
    out = Path(settings.BASE_DIR) / "artifacts" / "benchmarks" / f"latency_{name}.json"
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))
    print(json.dumps(res, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5)
