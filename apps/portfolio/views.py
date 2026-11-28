from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.accounts.authz import BUSINESS_ROLES, workspace_view
from apps.analytics import engine as E
from apps.analytics.views import _audit_query, _q, base_ctx, empty
from apps.core.charts import line_chart
from apps.datasets.context import current_dataset


@workspace_view(roles=BUSINESS_ROLES)
@require_GET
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
    chart = line_chart(labels, series, title=f"30+/60+/90+ DPD {'餘額' if measure == 'balance' else '件數'}比率走勢")
    expo = line_chart(labels, [("OPEN 本金餘額（百萬）", [float(r["open_balance"]) / 1e6 for r in rows])],
                      y_fmt=lambda v: f"{v:,.0f}", title="Active exposure 月度走勢（百萬 TWD）")
    return render(request, "portfolio/portfolio.html", base_ctx(request, ctx, rows=rows, latest=latest, prev=prev, by_prod=by_prod,
                  lu=lu, chart=chart, expo=expo, measure=measure, params=params))
