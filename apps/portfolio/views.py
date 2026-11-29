from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.accounts.authz import BUSINESS_ROLES, workspace_view
from apps.analytics import engine as E
from apps.analytics.views import _audit_query, _q, base_ctx, empty
from apps.analytics import insights as I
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
    expo_vals = [float(r["open_balance"]) / 1e8 if r["open_balance"] is not None else None for r in rows]
    big = max((v for v in expo_vals if v is not None), default=0) >= 10      # one decimal format for the whole axis
    expo = line_chart(labels, [("OPEN 本金餘額（億元）", expo_vals)],
                      y_fmt=(lambda v: f"{v:,.0f} 億") if big else (lambda v: f"{v:,.1f} 億"), title="Active exposure 月度走勢（億元 TWD）", height=260)
    labels_p, series_p = I.product_trends(ctx, params["as_of"], measure)
    prod_chart = line_chart([m.strftime("%Y-%m") for m in labels_p],
                            [(n, [float(v) if v is not None else None for v in vals]) for n, vals in series_p],
                            colors=[PRODUCT_COLORS.get(n, "#257DE0") for n, _ in series_p],
                            title=f"各產品 30+ DPD {'餘額' if measure == 'balance' else '件數'}比率走勢", width=600, height=340)
    dist = I.dpd_distribution(by_prod)
    keys = ["CURRENT", "1-29", "30-59", "60-89", "90+"]
    dist_chart = stacked_bar([(d["label"], d["shares"]) for d in dist], keys, DPD_BUCKET_COLORS,
                             title="as_of 月末 DPD 區間分布（DPD 已知之 OPEN 帳戶）", width=600,
                             tail=lambda sh: f"逾期 {sum(float(sh[k]) for k in keys[1:] if sh.get(k) is not None) * 100:.1f}%")
    facts = I.key_facts(ctx, params["product"], params["as_of"])
    return render(request, "portfolio/portfolio.html", base_ctx(request, ctx, rows=rows, latest=latest, prev=prev, by_prod=by_prod,
                  lu=lu, chart=chart, expo=expo, measure=measure, params=params, prod_chart=prod_chart, dist=dist,
                  dist_chart=dist_chart, dist_keys=keys, facts=facts))
