from django.conf import settings
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.authz import BUSINESS_ROLES, workspace_view
from apps.audit import service as audit
from apps.core.charts import bar_chart, line_chart
from apps.core.errors import AppError
from apps.datasets.context import current_dataset

from . import engine as E
from . import insights as I
from .models import MetricRun


def _q(request, *keys):
    return {k: request.GET.get(k) or None for k in keys}


def _audit_query(request, template, params):
    audit.record("analytics.query", actor=request.user, workspace_id=request.workspace.pk, resource_type="template",
                 resource_id=template, meta={k: str(v) for k, v in params.items() if k in
                                             ("as_of", "product", "dimension", "obs_month", "income_shock", "rate_shock")})


def base_ctx(request, ctx, **extra):
    d = {"ds": request.dataset, "months": ctx.months if ctx else [], "metric_version": E.METRIC_VERSION, "min_n": settings.MIN_GROUP_SIZE,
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
    shown = [r for r in res["rows"] if r.get("pp_diff") is not None]
    top = max(shown, key=lambda r: r["pp_diff"], default=None)
    top = top if top is not None and top["pp_diff"] > 0 else None
    t_months, t_series = I.segment_trend(ctx, params["dimension"], q["product"] or "ALL")
    trend_chart = line_chart([m.strftime("%Y-%m") for m in t_months],
                             [(n.split(":", 1)[-1] if ":" in n else n, [float(v) if v is not None else None for v in vals]) for n, vals in t_series],
                             title="近 6 個月各群組 30+ 事件率（抑制格不繪點）", highlight={str(top["label"])} if top else None)
    return render(request, "analytics/segments.html", base_ctx(request, ctx, res=res, params=params, chart=chart,
                  dimensions=[(k, v[0]) for k, v in E.GROUP_EXPRS.items()], trend_chart=trend_chart, top=top,
                  t_months=t_months, t_series=t_series))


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
    mobs_c, curves, counts = I.vintage_curves(ctx, q["product"] or "ALL", params["as_of"])
    worst, worst_gap, worst_mob = I.most_deviating(curves, counts)
    worst_test = I.deviation_test(curves, counts, worst, mobs_c.index(worst_mob)) if worst else None
    ref = I.peer_reference(curves, worst, counts) if worst else None
    curve_chart = line_chart([f"M{m}" for m in mobs_c], [(n, [float(x) if x is not None else None for x in v]) for n, v in curves],
                             title="累計曾 30+ 事件率曲線（依撥款季別彙總）", highlight={worst} if worst else None,
                             reference=(f"其他季別平均（對照 {worst}）", [float(x) if x is not None else None for x in ref]) if ref else None)
    fpd, _ = E.first_payment_default(ctx, q["product"] or "ALL", params["as_of"])
    _audit_query(request, "first_payment_default", params)
    # the tallest bar is emphasised only if it is significantly higher than the other cohorts (exact/z test, BH-corrected)
    from . import stats as ST
    vis = [r for r in fpd["rows"] if not r["suppressed"] and r["eligible"]]
    fpd_sig = False
    if len(vis) > 1:
        te, tn = sum(r["events"] for r in vis), sum(r["eligible"] for r in vis)
        ps = [ST.compare_proportions(r["events"], r["eligible"], te - r["events"], tn - r["eligible"])["p"] for r in vis]
        qs = ST.benjamini_hochberg(ps)
        top = max(range(len(vis)), key=lambda k: vis[k]["rate"])
        fpd_sig = qs[top] < 0.05 and vis[top]["rate"] > E.ratio(te - vis[top]["events"], tn - vis[top]["eligible"])
    fpd_chart = bar_chart([(r["cohort"].strftime("%Y-%m"), float(r["rate"]) if r["rate"] is not None else None) for r in fpd["rows"]],
                          title="首期逾期 proxy（依撥款月）", emphasize=fpd_sig)
    return render(request, "analytics/vintage.html", base_ctx(request, ctx, table=table, mobs=list(range(max_mob + 1)),
                  mode=mode, params=params, curve_chart=curve_chart, worst=worst, worst_gap=worst_gap, worst_mob=worst_mob, worst_test=worst_test, fpd_sig=fpd_sig,
                  worst_gap_pp=(worst_gap * 100 if worst_gap is not None else None), fpd=fpd, fpd_chart=fpd_chart))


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
    trend = I.roll_trend(ctx, q["product"] or "ALL")
    f = lambda v: float(v) if v is not None else None  # noqa: E731
    labels_t = [t["month"].strftime("%Y-%m") for t in trend]
    trend_chart = line_chart(labels_t, [("Roll-forward", [f(t["current_to_delinquent"]) for t in trend])],
                             title="CURRENT 帳戶下月轉為逾期之比率", width=600, height=340)
    trend_chart2 = line_chart(labels_t, [("30-59→60+/轉銷", [f(t["early_to_late"]) for t in trend]), ("Cure rate", [f(t["cure"]) for t in trend])],
                              title="早期逾期惡化與 Cure rate", width=600, height=340)
    from . import summary as S
    return render(request, "analytics/roll_rate.html", base_ctx(request, ctx, res=res, params=params, plain=S.roll_plain(res),
                  obs_months=ctx.months[:-1], trend=trend, trend_chart=trend_chart, trend_chart2=trend_chart2))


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
    for r in rows:   # scenario minus baseline, in percentage points
        for k in ("dbr", "dsr"):
            b, sc = r.get(f"{k}_over_share"), r.get(f"{k}_s_over_share")
            r[f"{k}_delta"] = None if b is None or sc is None else (sc - b) * 100   # pp
    total = next((r for r in rows if r["band"] == "ALL"), None)
    from . import summary as S
    plain = S.stress_plain(total, q["income_shock"] or "0", q["rate_shock"] or "0", E.DSR_THRESHOLD, E.DBR_THRESHOLD)
    return render(request, "analytics/stress.html", base_ctx(request, ctx, rows=rows, params=params, lu=lu, total=total, plain=plain,
                  income_shock=q["income_shock"] or "0", rate_shock=q["rate_shock"] or "0",
                  income_shocks=list(E.INCOME_SHOCKS), rate_shocks=list(E.RATE_SHOCKS),
                  dbr_threshold=E.DBR_THRESHOLD, dsr_threshold=E.DSR_THRESHOLD))


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def quality_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "資料品質")
    rows, params = E.data_quality(ctx)
    _audit_query(request, "data_quality", params)
    grid, months = {}, []
    for r in rows:
        if r["metric"] == "missing_month_after_open":
            grid[(r["product"], r["month"])] = r
            if r["month"] not in months:
                months.append(r["month"])
    months.sort()
    heat = [{"product": p, "label": E.PRODUCT_LABELS[p], "cells": [grid.get((p, m)) for m in months]} for p in I.PRODUCTS]
    summary = [r for r in rows if r["metric"] != "missing_month_after_open"]
    fpd, _ = E.first_payment_default(ctx)
    from datetime import date
    stale_days = (date.today() - ctx.dataset.as_of_date).days
    from . import summary as S
    return render(request, "analytics/quality.html", base_ctx(request, ctx, heat=heat, q_months=months, summary=summary, params=params,
                  plain=S.quality_plain(heat, summary),
                  fpd=fpd, stale_days=stale_days, stale=stale_days > 60))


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
                r["cum_known"] = f"<{settings.MIN_GROUP_SIZE}"
            if r["suppressed_cur"]:
                r["open_known"] = f"<{settings.MIN_GROUP_SIZE}"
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
        cols = ["label", "n_display", "events", "rate", "ci_low", "ci_high", "pp_diff", "rel", "p_value", "q_value", "suppressed"]
    elif name == "data_quality":
        rows, p = E.data_quality(ctx, raw.get("as_of"))
        cols = ["metric", "product", "month", "numerator", "denominator", "rate"]
    elif name == "dbr_stress":
        rows, p = E.dbr_stress(ctx, raw.get("income_shock") or "0", raw.get("rate_shock") or "0", raw.get("as_of"))
        cols = ["label", "n", "na_income", "dbr_median", "dbr_p90", "dbr_over_share", "dsr_median", "dsr_p90",
                "dsr_over_share", "dbr_s_median", "dsr_s_median", "dsr_s_over_share", "floating_loans_simulated",
                "floating_loans_missing_params"]
    elif name == "first_payment_default":
        res, p = E.first_payment_default(ctx, raw.get("product") or "ALL", raw.get("as_of"))
        rows = [{**r, "eligible": r["eligible"] if not r["suppressed"] else f"<{settings.MIN_GROUP_SIZE}"} for r in res["rows"]]
        cols = ["cohort", "loans", "eligible", "events", "rate", "unknown", "immature", "suppressed"]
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


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def research_view(request):
    """P1: offline public-data benchmark results (aggregate only, produced by research/uci_default/run.py)."""
    import json

    from django.conf import settings as dj
    path = dj.BASE_DIR / "research" / "results" / "uci_logreg.json"
    res = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    calib_chart = coef_rows = None
    if res:
        cb = res["calibration_deciles"]
        calib_chart = line_chart([f"D{c['bin']}" for c in cb], [("模型平均預測", [c["mean_pred"] for c in cb]),
                                                                ("實際違約率", [c["observed"] for c in cb])],
                                 title="校準：依預測分數十分位之平均預測 vs 實際（測試集）", width=600, height=340)
        coef_rows = sorted(res["standardized_coefficients"].items(), key=lambda kv: abs(kv[1]), reverse=True)
    rpath = dj.BASE_DIR / "research" / "results" / "uci_roll.json"
    roll = json.loads(rpath.read_text(encoding="utf-8")) if rpath.exists() else None
    roll_chart = None
    if roll:
        st = roll["per_step"]
        roll_chart = line_chart([f"{s['from'][5:]}→{s['to'][5:]}" for s in st],
                                [("正常→延遲", [s["current_to_delinquent"] for s in st]), ("Cure rate", [s["cure_rate"] for s in st])],
                                title="UCI 真實資料：逐月遷移（2005 年 4–9 月）", width=600, height=340)
    zh = {"historical 2005 Taiwan credit-card data; not representative of any current bank portfolio":
          "2005 年台灣信用卡歷史資料，不代表任何現行銀行組合。",
          "calibration is poor in the lowest-score decile (see calibration table): predicted probabilities must not be read as "
          "default probabilities without recalibration": "最低分十分位校準不佳（見校準表）：未經再校準前，預測值不可直接解讀為違約機率。",
          "association, not causation; coefficients are not individual explanations": "僅為關聯、非因果；係數不是個案解釋。",
          "no fairness evaluation (sensitive attributes deliberately excluded; formal governance required)":
          "未做公平性評估（刻意排除敏感屬性；需正式治理流程）。",
          "not a credit decision tool; no individual scores are stored or displayed": "非授信決策工具；不儲存、不顯示任何個人分數。"}
    limitations = [zh.get(x, x) for x in (res or {}).get("limitations", [])]
    audit.record("research.viewed", actor=request.user, workspace_id=request.workspace.pk, resource_type="research", resource_id="uci_350")
    return render(request, "analytics/research.html", {"res": res, "calib_chart": calib_chart, "limitations": limitations, "coef_rows": coef_rows, "roll": roll,
                                                       "roll_chart": roll_chart})


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def summary_view(request):
    """主管摘要: plain-language one-page report built from the same suppression-aware engine functions."""
    from . import summary as S
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "主管摘要")
    q = _q(request, "as_of")
    data = S.build(ctx, q["as_of"])
    for name in ("portfolio_monthly", "dpd_by_product", "group_event_rate", "roll_rate", "data_quality"):
        _audit_query(request, name, data["params"])   # every approved template the summary draws on is audited
    charts = {}
    if not data["empty"]:
        rows = data["rows"]
        charts["trend"] = line_chart([r["month"].strftime("%Y-%m") for r in rows],
                                     [("逾期 30 天以上比率", [float(r["rate30_accounts"]) if r["rate30_accounts"] is not None else None for r in rows])],
                                     title="逾期 30 天以上比率（每月月底）", height=280, colors=["#C2452D"])
        charts["products"] = bar_chart([(E.PRODUCT_LABELS[r["product"]], float(r["rate30_accounts"])) for r in data["products"]],
                                       title="各產品逾期 30 天以上比率", width=600, height=260)
        if data["hot_groups"]:
            charts["groups"] = bar_chart([(f"{g['label']} {g['group']}", float(g["rate"])) for g in data["hot_groups"]],
                                         title="明顯高於同產品平均的撥款批次", width=600, height=260)
    return render(request, "analytics/summary.html", base_ctx(request, ctx, s=data, charts=charts, params=data["params"]))


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def methodology_view(request):
    """分析方法說明: definitions, formulas, statistical methods, validation evidence (numbers read from artifacts)."""
    import json
    from pathlib import Path

    from django.conf import settings as dj

    from apps.alerts.rules import RULESET

    def load(rel):
        p = Path(dj.BASE_DIR) / rel
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except ValueError:
            return None
    scale = load("artifacts/benchmarks/accuracy_scale_50000.json")
    junit = None
    jp = Path(dj.BASE_DIR) / "artifacts" / "test-results" / "junit.xml"
    if jp.exists():
        import re
        head = jp.read_text(encoding="utf-8")[:2000]
        m = {k: int(v) for k, v in re.findall(r'(tests|failures|errors|skipped)="(\d+)"', head)}
        if m:
            junit = {"passed": m.get("tests", 0) - m.get("failures", 0) - m.get("errors", 0) - m.get("skipped", 0), **m}
    return render(request, "analytics/methodology.html", {"metric_version": E.METRIC_VERSION, "ruleset": RULESET["version"],
                                                          "min_n": settings.MIN_GROUP_SIZE, "scale": scale, "junit": junit})
