from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.accounts.authz import BUSINESS_ROLES, workspace_view
from apps.analytics import engine as E
from apps.analytics.views import _audit_query, _q, base_ctx, empty
from apps.analytics import insights as I
from apps.analytics import summary as S
from apps.core.charts import DPD_BUCKET_COLORS, DPD_COLORS, PRODUCT_COLORS, line_chart, stacked_bar
from apps.datasets.context import current_dataset


@require_GET
@workspace_view(roles=BUSINESS_ROLES)
def portfolio_view(request):
    ctx = current_dataset(request, required=False)
    if ctx is None:
        return empty(request, "授信組合總覽")
    q = _q(request, "product", "as_of", "measure")
    measure = "balance" if q["measure"] == "balance" else "accounts"
    rows, params = E.portfolio(ctx, q["product"] or "ALL", q["as_of"])
    _audit_query(request, "portfolio_monthly", params)
    by_prod, _ = E.dpd_by_product(ctx, params["as_of"])
    lu, _ = E.ltv_utilization(ctx, params["as_of"])
    latest = rows[-1] if rows else None
    prev = rows[-2] if len(rows) > 1 else None
    labels = [r["month"].strftime("%Y-%m") for r in rows]
    series = [(f"{t}+ DPD", [float(r[f"rate{t}_{measure}"]) if r[f"rate{t}_{measure}"] is not None else None for r in rows])
              for t in (30, 60, 90)]
    chart = line_chart(labels, series, colors=[DPD_COLORS["30+"], DPD_COLORS["60+"], DPD_COLORS["90+"]],
                       title=f"30+/60+/90+ DPD {'餘額' if measure == 'balance' else '件數'}比率走勢")
    # p control chart on the 30+ account rate (counts, so measure-independent): is a month outside normal variation?
    from apps.analytics import stats as ST
    base_win = slice(max(0, len(rows) - 13), len(rows) - 1)   # Phase-I baseline: 12 months before the latest month
    pc = ST.p_chart([r["dpd30_accounts"] for r in rows], [r["dpd_known_accounts"] for r in rows], baseline=base_win) if rows else None
    control_chart, control = None, None
    if pc:
        pts = pc["points"]
        b0, b1 = pc["baseline"]
        control_chart = line_chart(labels, [("30+ 件數比率", [p["p"] for p in pts]),
                                            ("基準平均", [pc["centre"] if p["p"] is not None and i >= b0 else None for i, p in enumerate(pts)]),
                                            ("管制上限 +3σ", [p["ucl"] if i >= b0 else None for i, p in enumerate(pts)]),
                                            ("管制下限 −3σ", [p["lcl"] if i >= b0 else None for i, p in enumerate(pts)])],
                                   colors=["#C2452D", "#55657A", "#1F5E9E", "#1F5E9E"], dashed={"基準平均", "管制上限 +3σ", "管制下限 −3σ"},
                                   title="30+ 件數比率 p 管制圖", height=300)
        names = {"above": "超出管制上限", "below": "低於管制下限", "run_above": "連續 8 個月高於平均",
                 "run_below": "連續 8 個月低於平均", "trend_up": "連續 6 個月上升"}
        control = {"centre": pc["centre"], "signals": [(labels[i], names[k]) for i, k in pc["signals"]],
                   "mk": ST.mann_kendall_hr([r["rate30_accounts"] for r in rows[-12:]]),
                   "base_from": labels[b0] if b0 < len(labels) else None, "base_to": labels[b1 - 1] if b1 else None}
    vis = [r for r in rows if not r.get("suppressed")]
    fl = S.flows(ctx, vis[-2]["month"]) if len(vis) > 1 and (q["product"] or "ALL") == "ALL" else None   # paired flows (ALL only)
    expo_vals = [float(r["open_balance"]) / 1e8 if r["open_balance"] is not None else None for r in rows]
    big = max((v for v in expo_vals if v is not None), default=0) >= 10      # one decimal format for the whole axis
    expo = line_chart(labels, [("在外餘額（億元）", expo_vals)],
                      y_fmt=(lambda v: f"{v:,.0f} 億") if big else (lambda v: f"{v:,.1f} 億"), title="在外餘額月度走勢（億元）", height=260)
    labels_p, series_p = I.product_trends(ctx, params["as_of"], measure)
    prod_chart = line_chart([m.strftime("%Y-%m") for m in labels_p],
                            [(n, [float(v) if v is not None else None for v in vals]) for n, vals in series_p],
                            colors=[PRODUCT_COLORS.get(n, "#257DE0") for n, _ in series_p],
                            title=f"各產品 30+ DPD {'餘額' if measure == 'balance' else '件數'}比率走勢", width=600, height=340)
    dist = I.dpd_distribution(by_prod)
    keys = ["CURRENT", "1-29", "30-59", "60-89", "90+"]
    dist_chart = stacked_bar([(d["label"], d["shares"]) for d in dist], keys, DPD_BUCKET_COLORS,
                             title="月底逾期天數分布（逾期天數已知的還款中帳戶）", width=600,
                             labels=["正常", "1–29 天", "30–59 天", "60–89 天", "90 天以上"],
                             tail=lambda sh: f"逾期 {sum(float(sh[k]) for k in keys[1:] if sh.get(k) is not None) * 100:.1f}%")
    facts = I.key_facts(ctx, params["product"], params["as_of"])
    return render(request, "portfolio/portfolio.html", base_ctx(request, ctx, rows=rows, latest=latest, prev=prev, by_prod=by_prod,
                  lu=lu, chart=chart, expo=expo, measure=measure, params=params, prod_chart=prod_chart, dist=dist,
                  dist_chart=dist_chart, dist_keys=keys, facts=facts, plain=S.portfolio_plain(rows, fl, by_prod),
                  control_chart=control_chart, control=control))
