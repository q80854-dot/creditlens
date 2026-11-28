from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.authz import BUSINESS_ROLES, workspace_view
from apps.audit import service as audit
from apps.core.charts import bar_chart, line_chart
from apps.core.errors import AppError
from apps.datasets.context import current_dataset

from . import engine as E
from .models import MetricRun


def _q(request, *keys):
    return {k: request.GET.get(k) or None for k in keys}


def _audit_query(request, template, params):
    audit.record("analytics.query", actor=request.user, workspace_id=request.workspace.pk, resource_type="template",
                 resource_id=template, meta={k: str(v) for k, v in params.items() if k in
                                             ("as_of", "product", "dimension", "obs_month", "income_shock", "rate_shock")})


def base_ctx(request, ctx, **extra):
    d = {"ds": request.dataset, "months": ctx.months if ctx else [], "metric_version": E.METRIC_VERSION,
         "products": [(p, E.PRODUCT_LABELS[p]) for p in E.PRODUCTS]}
    d.update(extra)
    return d


def empty(request, page):
    return render(request, "empty.html", {"page": page})


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def segments_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "客群分析")
    q = _q(request, "dimension", "product", "as_of")
    res, params = E.segments(ctx, q["dimension"] or "product", q["product"] or "ALL", q["as_of"])
    _audit_query(request, "group_event_rate", params)
    chart = bar_chart([(r["label"], float(r["rate"]) if r["rate"] is not None else None) for r in res["rows"]],
                      title="分群 30+ DPD 事件率")
    return render(request, "analytics/segments.html", base_ctx(request, ctx, res=res, params=params, chart=chart,
                  dimensions=[(k, v[0]) for k, v in E.GROUP_EXPRS.items()]))


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def vintage_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "Vintage")
    q = _q(request, "product", "as_of", "mode")
    rows, params = E.vintage(ctx, q["product"] or "ALL", q["as_of"])
    _audit_query(request, "vintage_by_cohort", params)
    mode = "current" if q["mode"] == "current" else "cumulative"
    cohorts = sorted({r["cohort"] for r in rows})
    max_mob = max((r["mob"] for r in rows), default=0)
    grid = {(r["cohort"], r["mob"]): r for r in rows}
    table = []
    for c in cohorts:
        cells = []
        for m in range(max_mob + 1):
            r = grid.get((c, m))
            if r is None:
                cells.append(None)  # immature: left blank
            else:
                cells.append({"rate": r["cum_rate"] if mode == "cumulative" else r["cur_rate"],
                              "n": r["cum_known"] if mode == "cumulative" else r["open_known"],
                              "unknown": r["cum_unknown"], "suppressed": r["suppressed_cum"] if mode == "cumulative" else r["suppressed_cur"],
                              "closed": r["cum_closed"]})
        size = grid.get((c, 0))
        table.append({"cohort": c, "size": size["cohort_n"] if size else None, "cells": cells})
    return render(request, "analytics/vintage.html", base_ctx(request, ctx, table=table, mobs=list(range(max_mob + 1)),
                  mode=mode, params=params))


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def roll_rate_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "Roll Rate")
    q = _q(request, "product", "obs_month")
    if len(ctx.months) < 2:
        return render(request, "analytics/roll_rate.html", base_ctx(request, ctx, res=None, params={},
                      notice="此資料版本僅有一個月份，沒有下一期資料，無法計算遷移（不可將缺漏視為結清）。"))
    res, params = E.roll_rate(ctx, q["obs_month"], q["product"] or "ALL")
    _audit_query(request, "roll_rate", params)
    return render(request, "analytics/roll_rate.html", base_ctx(request, ctx, res=res, params=params,
                  obs_months=ctx.months[:-1]))


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def stress_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "壓力測試")
    q = _q(request, "income_shock", "rate_shock", "as_of")
    rows, params = E.dbr_stress(ctx, q["income_shock"] or "0", q["rate_shock"] or "0", q["as_of"])
    _audit_query(request, "dbr_stress", params)
    lu, _ = E.ltv_utilization(ctx, q["as_of"])
    return render(request, "analytics/stress.html", base_ctx(request, ctx, rows=rows, params=params, lu=lu,
                  income_shock=q["income_shock"] or "0", rate_shock=q["rate_shock"] or "0",
                  income_shocks=list(E.INCOME_SHOCKS), rate_shocks=list(E.RATE_SHOCKS),
                  dbr_threshold=E.DBR_THRESHOLD, dsr_threshold=E.DSR_THRESHOLD))


# ---------------------------------------------------------------- SQL workbench (F08)
def workbench_rows(ctx, name, raw):
    """Aggregate, suppression-applied rows for display/export. Same functions as the dashboards."""
    if name == "portfolio_monthly":
        rows, p = E.portfolio(ctx, raw.get("product") or "ALL", raw.get("as_of"))
        cols = ["month", "open_accounts", "open_balance", "dpd_known_accounts", "dpd_missing_accounts", "dpd30_accounts",
                "rate30_accounts", "rate30_balance", "rate90_accounts", "rate90_balance"]
    elif name == "dpd_by_product":
        rows, p = E.dpd_by_product(ctx, raw.get("as_of"))
        cols = ["product", "open_accounts", "open_balance", "dpd_known_accounts", "dpd_missing_accounts",
                "rate30_accounts", "rate30_balance", "rate60_accounts", "rate90_accounts", "rate90_balance"]
    elif name == "vintage_by_cohort":
        rows, p = E.vintage(ctx, raw.get("product") or "ALL", raw.get("as_of"))
        cols = ["cohort", "mob", "cum_known", "cum_unknown", "cum_rate", "open_known", "cur_rate"]
        for r in rows:
            if r["suppressed_cum"]:
                r["cum_known"] = f"<{30}"
            if r["suppressed_cur"]:
                r["open_known"] = f"<{30}"
    elif name == "roll_rate":
        res, p = E.roll_rate(ctx, raw.get("obs_month"), raw.get("product") or "ALL")
        rows = []
        for m in res["matrix"]:
            for c in m["cells"]:
                rows.append({"from_state": m["from"], "to_state": c["to"], "accounts": "抑制" if m["suppressed"] else c["count"],
                             "row_pct": c["pct"]})
        cols = ["from_state", "to_state", "accounts", "row_pct"]
    elif name == "group_event_rate":
        res, p = E.segments(ctx, raw.get("dimension") or "product", "ALL", raw.get("as_of"))
        rows = res["rows"]
        cols = ["label", "n_display", "events", "rate", "ci_low", "ci_high", "pp_diff", "rel", "suppressed"]
    elif name == "data_quality":
        rows, p = E.data_quality(ctx, raw.get("as_of"))
        cols = ["metric", "product", "month", "numerator", "denominator", "rate"]
    elif name == "dbr_stress":
        rows, p = E.dbr_stress(ctx, raw.get("income_shock") or "0", raw.get("rate_shock") or "0", raw.get("as_of"))
        cols = ["label", "n", "na_income", "dbr_median", "dbr_p90", "dbr_over_share", "dsr_median", "dsr_p90",
                "dsr_over_share", "dbr_s_median", "dsr_s_median", "dsr_s_over_share", "floating_loans_simulated",
                "floating_loans_missing_params"]
    elif name == "ltv_utilization":
        rows, p = E.ltv_utilization(ctx, raw.get("as_of"))
        cols = ["metric", "n", "na_count", "median", "p90", "over_share", "threshold"]
    else:
        raise AppError(404, "UNKNOWN_TEMPLATE", "未核准的查詢模板。")
    return cols, [{c: r.get(c) for c in cols} for r in rows], p


@require_http_methods(["GET", "POST"])
@workspace_view(roles=BUSINESS_ROLES)
def sql_workbench(request):
    """GET shows the approved templates; POST (CSRF-protected) executes one and records a MetricRun."""
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "SQL 工作台")
    name = request.POST.get("template") if request.method == "POST" else request.GET.get("template")
    result = None
    if name and request.method == "POST":
        if name not in E.TEMPLATES:
            raise AppError(404, "UNKNOWN_TEMPLATE", "未核准的查詢模板。")
        # the form posts every control; only the selected template's declared parameters are used
        raw = {k: request.POST[k] for k in E.TEMPLATES[name].params if request.POST.get(k)}
        p = E.validate_params(ctx, name, raw)
        cols, rows, p = workbench_rows(ctx, name, raw)
        sql = E.render_sql(name, p).replace("%%", "%")
        rh = E.result_hash(name, p, rows)
        run = MetricRun.objects.create(workspace_id=request.workspace.pk, dataset=ctx.dataset, template=name,
                                       as_of_date=p.get("as_of") or p.get("next_month") or ctx.dataset.as_of_date,
                                       metric_version=E.METRIC_VERSION,
                                       filter_json={k: str(v) for k, v in p.items() if k != "dataset_id"},
                                       result_hash=rh, row_count=len(rows), actor_id=str(request.user.pk))
        _audit_query(request, name, p)
        bound = {k: (str(v) if k != "dataset_id" else f"{str(v)[:8]}…（目前資料版本）") for k, v in p.items()}
        result = {"name": name, "cols": cols, "rows": rows, "sql": sql, "bound": bound, "hash": rh, "run": run}
    return render(request, "analytics/sql.html", base_ctx(request, ctx, templates=E.TEMPLATES.values(), result=result,
                  selected=name, dimensions=[(k, v[0]) for k, v in E.GROUP_EXPRS.items()],
                  income_shocks=list(E.INCOME_SHOCKS), rate_shocks=list(E.RATE_SHOCKS), obs_months=ctx.months[:-1]))


_ = line_chart
