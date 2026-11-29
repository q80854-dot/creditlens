#!/usr/bin/env python
"""Scale run (spec P1: 50,000 customers, >=12 monthly snapshots): import through the normal validation
pipeline, cross-check every approved template against the independent reference implementation, and
measure latency (p50/p95) per template. Runs on the TEST database only.

NOTE: at this size monthly_snapshots exceeds the P0 single-file web-upload contract (250k rows / 25 MiB / 30 s),
so this harness raises those limits in-process ONLY; the web upload path keeps the P0 limits."""
import json
import os
import platform
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_test")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import django  # noqa: E402

django.setup()
from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402

from apps.accounts.models import Workspace  # noqa: E402
from apps.analytics import engine as E  # noqa: E402
from apps.datasets.importer import import_directory  # noqa: E402
from apps.datasets.synthetic import generate  # noqa: E402
from tests.reference.reference_metrics import Ref  # noqa: E402

N = int(os.environ.get("SCALE_CUSTOMERS", "50000"))
RUNS = int(os.environ.get("SCALE_RUNS", "15"))
SKIP_REF = os.environ.get("SCALE_SKIP_REF") == "1"   # very large runs: the in-memory Python reference would not fit in RAM
_k = max(1, N // 50_000)   # limits grow with the run size (harness process only)
settings.IMPORT_MAX_ROWS = 2_000_000 * _k
settings.IMPORT_MAX_FILE_BYTES = 400 * 1024 * 1024 * _k
settings.IMPORT_MAX_BATCH_BYTES = 800 * 1024 * 1024 * _k
settings.IMPORT_PARSE_TIMEOUT_SECONDS = 600 * _k


def crosscheck(ctx, ref):
    mism = []
    checks = 0
    for product in E.PRODUCTS:
        _, rows, _ = E.execute(ctx, "portfolio_monthly", {"product": product})
        for a, b in zip(rows, ref.portfolio(product, ctx.months[-1]), strict=True):
            for k, v in b.items():
                checks += 1
                if a[k] != v:
                    mism.append(("portfolio", product, k))
        _, rows, _ = E.execute(ctx, "vintage_by_cohort", {"product": product})
        exp = ref.vintage(product, ctx.months[-1])
        got = {(r["cohort"], r["mob"]): r for r in rows}
        for key, e in exp.items():
            for k in ("cohort_n", "cum_known", "cum_events", "cum_unknown", "open_known", "cur30"):
                checks += 1
                if key not in got or got[key][k] != e.get(k, 0):
                    mism.append(("vintage", product, str(key), k))
        for obs in ctx.months[-4:-1]:
            _, rows, _ = E.execute(ctx, "roll_rate", {"product": product, "obs_month": obs})
            checks += 1
            if {(r["from_state"], r["to_state"]): r["accounts"] for r in rows} != ref.roll(obs, product):
                mism.append(("roll", product, str(obs)))
    for dim in E.GROUP_EXPRS:
        _, rows, _ = E.execute(ctx, "group_event_rate", {"dimension": dim})
        checks += 1
        if {(r["group_key"], r["product"]): (r["n"], r["events"]) for r in rows} != ref.groups(dim, ctx.months[-1]):
            mism.append(("groups", dim))
    for product in E.PRODUCTS:
        _, rows, _ = E.execute(ctx, "first_payment_default", {"product": product})
        got = {(r["cohort"], r["product"]): {k: r[k] for k in ("loans", "eligible", "events", "unknown", "immature")} for r in rows}
        exp = {k: {f: v.get(f, 0) for f in ("loans", "eligible", "events", "unknown", "immature")} for k, v in ref.fpd(product, ctx.months[-1]).items()}
        checks += len(exp)
        if got != exp:
            mism.append(("fpd", product))
    _, rows, _ = E.execute(ctx, "data_quality", {})
    checks += 1
    if {(r["metric"], r["product"], r["month"]): (r["numerator"], r["denominator"]) for r in rows} != ref.data_quality(ctx.months[-1]):
        mism.append(("data_quality",))
    _, rows, _ = E.execute(ctx, "dbr_stress", {"income_shock": "20", "rate_shock": "200"})
    exp = ref.dbr_stress(ctx.months[-1], E.INCOME_SHOCKS["20"], E.RATE_SHOCKS["200"])
    for r in rows:
        for k, v in exp[r["band"]].items():
            checks += 1
            ok = (abs(float(r[k]) - float(v)) <= 1e-9 * max(1, abs(float(v)))) if k.endswith(("median", "p90")) and v is not None else r[k] == v
            if not ok:
                mism.append(("dbr", r["band"], k))
    return checks, mism


def main():
    res = {"customers": N, "env": {"python": platform.python_version(), "os": platform.platform(), "cpus": os.cpu_count()}}
    with connection.cursor() as cur:
        cur.execute("SHOW server_version")
        res["env"]["postgres"] = cur.fetchone()[0]
    with tempfile.TemporaryDirectory(dir=settings.STAGING_DIR) as tmp:
        t = time.monotonic()
        paths = generate(Path(tmp), n_customers=N, extra_loans=N // 5, seed=42)
        res["generate_s"] = round(time.monotonic() - t, 1)
        res["file_rows"] = {k: sum(1 for _ in open(p)) - 1 for k, p in paths.items()}
        res["file_mib"] = {k: round(os.path.getsize(p) / 2**20, 1) for k, p in paths.items()}
        ws = Workspace.objects.create(name=f"scale-{N}-{int(time.time())}")
        with connection.cursor() as cur:
            cur.execute(f"SET statement_timeout = '{300 * _k}s'")  # harness session only (bulk publish of ~1M rows)
        t = time.monotonic()
        ds = import_directory(ws.pk, f"scale-{N}", paths, "scale-harness", seed=42)
        res["import_publish_s"] = round(time.monotonic() - t, 1)
        ctx = E.DatasetCtx.of(ds)
        with connection.cursor() as cur:
            cur.execute("SELECT pg_database_size(current_database())")
            res["db_size_mib_after_import"] = round(cur.fetchone()[0] / 2**20)
        mism = []
        checks = 0
        if SKIP_REF:
            res["crosscheck"] = "NOT_RUN (SCALE_SKIP_REF=1: reference implementation needs too much memory at this size)"
        else:
            checks, mism = crosscheck(ctx, Ref(paths))
            res["crosscheck"] = {"checks": checks, "mismatches": len(mism), "examples": mism[:10]}
        lat = {}
        for name, params in [("portfolio_monthly", {}), ("dpd_by_product", {}), ("vintage_by_cohort", {}), ("roll_rate", {}),
                             ("group_event_rate", {"dimension": "history_band"}), ("data_quality", {}),
                             ("dbr_stress", {"income_shock": "30", "rate_shock": "200"}), ("ltv_utilization", {}),
                             ("first_payment_default", {})]:
            xs = []
            try:
                for _ in range(RUNS):
                    t = time.monotonic()
                    E.execute(ctx, name, params)
                    xs.append((time.monotonic() - t) * 1000)
            except Exception as e:   # noqa: BLE001 - record the failure (e.g. the 5 s statement timeout) instead of crashing
                lat[name] = {"error": type(e).__name__, "detail": str(e).split("\n")[0][:120], "completed_runs": len(xs)}
                continue
            xs.sort()
            lat[name] = {"p50_ms": round(statistics.median(xs), 1), "p95_ms": round(xs[int(0.95 * (len(xs) - 1))], 1), "max_ms": round(xs[-1], 1)}
        res[f"latency_warm_{RUNS}runs"] = lat
        res["peak_rss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    out = Path(settings.BASE_DIR) / "artifacts" / "benchmarks" / f"accuracy_scale_{N}.json"
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))
    print(json.dumps(res, ensure_ascii=False, default=str))
    return 0 if not mism and not any("error" in v for v in lat.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
