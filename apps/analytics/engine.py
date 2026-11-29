"""Approved-template executor + metric post-processing (M01-M13).

Only templates in TEMPLATES can run. Parameters are validated against fixed enums/allowlists and
bound by psycopg (never interpolated). The only text substitution is {group_expr}, chosen from the
fixed GROUP_EXPRS dict. Runs on the 'analytics' alias (creditlens_ro: SELECT on analytics.* views only,
default_transaction_read_only) with SET LOCAL statement_timeout and the RLS workspace context.
"""
import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.db import OperationalError, connections, transaction

from apps.core.errors import AppError
from apps.datasets.synthetic import add_months

METRIC_VERSION = "m-2026.11-v3"
SQL_DIR = Path(settings.BASE_DIR) / "sql" / "approved"
MAX_ROWS = 1000
STATEMENT_TIMEOUT = "5s"
PRODUCTS = ["ALL", "PERSONAL_LOAN", "CREDIT_CARD", "MORTGAGE"]
PRODUCT_LABELS = {"ALL": "全部產品", "PERSONAL_LOAN": "個人信貸", "CREDIT_CARD": "信用卡", "MORTGAGE": "房貸"}
INCOME_SHOCKS = {"0": Decimal("0"), "10": Decimal("0.10"), "20": Decimal("0.20"), "30": Decimal("0.30")}
RATE_SHOCKS = {"0": Decimal("0"), "100": Decimal("0.01"), "200": Decimal("0.02")}
DBR_THRESHOLD = Decimal("22")    # illustrative proxy threshold (multiples of monthly income); not a compliance test
DSR_THRESHOLD = Decimal("0.5")   # illustrative
GROUP_EXPRS = {
    "product": ("產品", "a.product"),
    "cohort_quarter": ("撥款季別", "to_char(a.origination_date, 'YYYY-\"Q\"Q')"),
    "mob_band": ("帳齡區間 (MOB)", "CASE WHEN a.mob < 6 THEN '1:MOB 0-5' WHEN a.mob < 12 THEN '2:MOB 6-11' "
                                  "WHEN a.mob < 24 THEN '3:MOB 12-23' ELSE '4:MOB 24+' END"),
    "income_band": ("月收入區間", "CASE WHEN c.inc IS NULL OR c.inc = 0 THEN '0:N/A' WHEN c.inc < 30000 THEN '1:<30k' "
                                "WHEN c.inc < 50000 THEN '2:30-50k' WHEN c.inc < 80000 THEN '3:50-80k' ELSE '4:80k+' END"),
    "dsr_band": ("償債比區間", "CASE WHEN c.inc IS NULL OR c.inc = 0 OR c.pay IS NULL THEN '0:N/A' WHEN c.pay / c.inc < 0.2 THEN '1:<20%%' "
                             "WHEN c.pay / c.inc < 0.4 THEN '2:20-40%%' WHEN c.pay / c.inc < 0.6 THEN '3:40-60%%' ELSE '4:60%%+' END"),
    # missing months / unknown dpd are never treated as a clean history: a band below 30+ requires every prior month
    # in the window (since origination, at most 6) to be observed with known dpd
    "history_band": ("近6月最高逾期", "CASE WHEN h.max_prior_dpd >= 30 THEN '3:30+' "
                                    "WHEN coalesce(h.known_months, 0) < least(6, a.mob) THEN '4:前期資料不完整' "
                                    "WHEN h.max_prior_dpd IS NULL THEN '0:無前期資料' WHEN h.max_prior_dpd = 0 THEN '1:0' "
                                    "ELSE '2:1-29' END"),
}
SENSITIVE_DIMENSIONS = {"gender", "sex", "ethnicity", "religion", "health", "marital_status", "region", "age", "education"}


@dataclass
class Template:
    name: str
    title: str
    params: list
    description: str
    group_by: bool = False


TEMPLATES = {
    "portfolio_monthly": Template("portfolio_monthly", "組合月度走勢（M01–M03）", ["as_of", "product"], "OPEN 本金、30+/60+/90+ 件數與餘額"),
    "dpd_by_product": Template("dpd_by_product", "產品別逾期（M02/M03）", ["as_of"], "as_of 月末各產品逾期件數與餘額"),
    "vintage_by_cohort": Template("vintage_by_cohort", "Vintage 撥款批次（M08）", ["as_of", "product"], "撥款月 × MOB 當期與累計 30+"),
    "roll_rate": Template("roll_rate", "Roll Rate 遷移矩陣（M09/M10）", ["obs_month", "product"], "t→t+1 同帳戶狀態遷移"),
    "group_event_rate": Template("group_event_rate", "分群事件率（M12）", ["as_of", "dimension"], "群組 30+ 事件數與樣本", True),
    "data_quality": Template("data_quality", "資料品質（M13）", ["as_of"], "缺漏與缺月比例（明確分母）"),
    "dbr_stress": Template("dbr_stress", "DBR／償債比與壓力測試（M04/M05/F06）", ["as_of", "income_shock", "rate_shock"], "收入區間分布與情境"),
    "ltv_utilization": Template("ltv_utilization", "LTV 與額度使用率（M06/M07）", ["as_of"], "房貸 LTV、信用卡使用率"),
    "first_payment_default": Template("first_payment_default", "首期逾期 proxy（M11）", ["as_of", "product"],
                                      "首期到期後 3 個月末內 30+／轉銷；僅含觀察窗完整者"),
}


@dataclass
class DatasetCtx:
    workspace_id: object
    dataset: object
    months: list = field(default_factory=list)

    @classmethod
    def of(cls, ds):
        months, m = [], ds.first_month_end
        while m <= ds.as_of_date:
            months.append(m)
            m = add_months(m, 1)
        return cls(ds.workspace_id, ds, months)


def load_sql(name: str) -> str:
    if name not in TEMPLATES:
        raise AppError(404, "UNKNOWN_TEMPLATE", "未核准的查詢模板。")
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def _month(ctx: DatasetCtx, v) -> date:
    if isinstance(v, date):
        d = v
    else:
        try:
            d = date.fromisoformat(str(v))
        except ValueError:
            raise AppError(400, "INVALID_MONTH", "月份參數不正確。") from None
    if d not in ctx.months:
        raise AppError(400, "MONTH_OUT_OF_RANGE", "月份不在此資料版本範圍內（不可使用觀察日之後的資料）。")
    return d


def validate_params(ctx: DatasetCtx, name: str, raw: dict) -> dict:
    t = TEMPLATES.get(name)
    if t is None:
        raise AppError(404, "UNKNOWN_TEMPLATE", "未核准的查詢模板。")
    unknown = set(raw) - set(t.params) - {"template"}
    if unknown:
        raise AppError(400, "UNKNOWN_PARAMETER", "包含未允許的參數。")
    p = {"dataset_id": ctx.dataset.id}
    for k in t.params:
        v = raw.get(k)
        if k == "as_of":
            p["as_of"] = _month(ctx, v) if v else ctx.dataset.as_of_date
        elif k == "obs_month":
            om = _month(ctx, v) if v else (ctx.months[-2] if len(ctx.months) > 1 else ctx.months[-1])
            nm = add_months(om, 1)
            if nm > ctx.dataset.as_of_date:
                raise AppError(400, "NO_FORWARD_WINDOW", "觀察月沒有下一期資料，無法計算遷移（不可視為結清）。")
            p["obs_month"], p["next_month"] = om, nm
        elif k == "product":
            v = v or "ALL"
            if v not in PRODUCTS:
                raise AppError(400, "INVALID_PRODUCT", "產品參數不正確。")
            p["product"] = v
        elif k == "dimension":
            v = v or "product"
            if v in SENSITIVE_DIMENSIONS:
                raise AppError(400, "SENSITIVE_DIMENSION_FORBIDDEN", "禁止使用敏感或代理特徵分群。")
            if v not in GROUP_EXPRS:
                raise AppError(400, "INVALID_DIMENSION", "分群維度不在核准清單。")
            p["dimension"] = v
        elif k == "income_shock":
            v = str(v or "0")
            if v not in INCOME_SHOCKS:
                raise AppError(400, "INVALID_SCENARIO", "情境參數不在核准清單。")
            p["income_shock"] = INCOME_SHOCKS[v]
        elif k == "rate_shock":
            v = str(v or "0")
            if v not in RATE_SHOCKS:
                raise AppError(400, "INVALID_SCENARIO", "情境參數不在核准清單。")
            p["rate_shock"] = RATE_SHOCKS[v]
    if name == "dbr_stress":
        p["dbr_threshold"], p["dsr_threshold"] = DBR_THRESHOLD, DSR_THRESHOLD
    return p


def render_sql(name: str, params: dict) -> str:
    sql = load_sql(name)
    if TEMPLATES[name].group_by:
        sql = sql.replace("{group_expr}", GROUP_EXPRS[params["dimension"]][1])
    return sql


def execute(ctx: DatasetCtx, name: str, raw_params: dict):
    """Returns (columns, rows, params). Raises AppError on timeout / limit."""
    params = validate_params(ctx, name, raw_params)
    sql = render_sql(name, params)
    bind = {k: v for k, v in params.items() if k != "dimension"}
    conn = connections["analytics"]
    try:
        with transaction.atomic(using="analytics"):
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.workspace_id', %s, true)", [str(ctx.workspace_id)])
                cur.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")  # nosec B608 - constant
                cur.execute(sql, bind)
                cols = [c.name for c in cur.description]
                rows = cur.fetchmany(MAX_ROWS + 1)
    except OperationalError as exc:
        if "statement timeout" in str(exc) or "canceling statement" in str(exc):
            raise AppError(503, "QUERY_TIMEOUT", "查詢逾時（上限 5 秒），請縮小範圍。") from None
        raise
    if len(rows) > MAX_ROWS:
        raise AppError(400, "RESULT_TOO_LARGE", f"聚合結果超過 {MAX_ROWS} 列上限。")
    return cols, [dict(zip(cols, r, strict=True)) for r in rows], params


def result_hash(name, params, rows) -> str:
    payload = json.dumps({"t": name, "v": METRIC_VERSION, "p": {k: str(v) for k, v in params.items()}, "r": rows},
                         sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


# ---------------------------------------------------------------- ratio helpers
def ratio(num, den):
    """Zero / missing denominator => None (displayed N/A, never 0%)."""
    if den is None or num is None or den == 0:
        return None
    return Decimal(num) / Decimal(den)


def wilson(events: int, n: int, z: float = 1.959963984540054):
    if not n:
        return None, None
    p = events / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


# ---------------------------------------------------------------- metrics
_KEEP = {"month", "product", "suppressed"}


def _suppress(r):
    for k in list(r):
        if k not in _KEEP:
            r[k] = None
    r["suppressed"] = True


_SIZE_CACHE = {}
_ROWS_CACHE = {}


def _cached_rows(ctx, name, raw):
    """Rows of an approved template, cached per published (immutable) dataset version. Used only for suppression guards."""
    import copy
    key = (str(ctx.dataset.pk), str(ctx.dataset.sha256), name, tuple(sorted((k, str(v)) for k, v in raw.items())))
    if key not in _ROWS_CACHE:
        if len(_ROWS_CACHE) > 256:
            _ROWS_CACHE.clear()
        _ROWS_CACHE[key] = execute(ctx, name, raw)[1]
    return copy.deepcopy(_ROWS_CACHE[key])


def _cross_product_small(ctx, name, raw, key, size, min_n):
    """Keys whose cell is 1..min_n-1 in ANY single product. In the ALL view such cells are hidden: otherwise ALL minus the
    other products' (visible) cells recovers the small product's cell exactly (differencing). Hiding the ALL cell, not
    the other products' cells, keeps every single-product analysis intact."""
    small = set()
    for p in PRODUCTS[1:]:
        sizes = {}
        for r in _cached_rows(ctx, name, {**raw, "product": p}):
            sizes[key(r)] = sizes.get(key(r), 0) + size(r)
        small |= {k for k, n in sizes.items() if 0 < n < min_n}
    return small


def _product_sizes(ctx, as_of):
    """{month: {product: open_accounts}}; published datasets are immutable, so the result is cached per version."""
    key = (str(ctx.dataset.pk), str(ctx.dataset.sha256), str(as_of))
    if key not in _SIZE_CACHE:
        sizes = {}
        for p in PRODUCTS[1:]:
            _, rows, _ = execute(ctx, "portfolio_monthly", {"product": p, "as_of": as_of})
            for r in rows:
                sizes.setdefault(r["month"], {})[p] = r["open_accounts"]
        if len(_SIZE_CACHE) > 64:
            _SIZE_CACHE.clear()
        _SIZE_CACHE[key] = sizes
    return _SIZE_CACHE[key]


def portfolio(ctx, product="ALL", as_of=None, min_n=None):
    """Monthly portfolio. A month row is suppressed when its OPEN accounts are 1..min_n-1; in a product view also when
    any product is that small in the month (otherwise ALL minus the other products would reveal it)."""
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "portfolio_monthly", {"product": product, "as_of": as_of})
    sizes = _product_sizes(ctx, params["as_of"]) if product != "ALL" and min_n > 0 else {}
    for r in rows:
        r["suppressed"] = False
        for t in (30, 60, 90):
            r[f"rate{t}_accounts"] = ratio(r[f"dpd{t}_accounts"], r["dpd_known_accounts"])
            r[f"rate{t}_balance"] = ratio(r[f"dpd{t}_balance"], r["dpd_known_balance"])
        small = 0 < r["open_accounts"] < min_n
        guard = any(0 < v < min_n for v in sizes.get(r["month"], {}).values())
        if small or guard:
            _suppress(r)
    return rows, params


def dpd_by_product(ctx, as_of=None, min_n=None):
    """Per-product DPD at as_of, with primary (1..min_n-1 OPEN accounts) and complementary suppression."""
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "dpd_by_product", {"as_of": as_of})
    for r in rows:
        r["suppressed"] = False
        for t in (30, 60, 90):
            r[f"rate{t}_accounts"] = ratio(r[f"dpd{t}_accounts"], r["dpd_known_accounts"])
            r[f"rate{t}_balance"] = ratio(r[f"dpd{t}_balance"], r["dpd_known_balance"])
    hidden = [r for r in rows if 0 < r["open_accounts"] < min_n]
    visible = sorted((r for r in rows if r["open_accounts"] >= min_n), key=lambda r: r["open_accounts"])
    if len(hidden) == 1 and visible:
        hidden.append(visible[0])
    for r in hidden:
        _suppress(r)
    return rows, params


def vintage(ctx, product="ALL", as_of=None, min_n=None):
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "vintage_by_cohort", {"product": product, "as_of": as_of})
    g_cum = g_cur = set()
    if product == "ALL" and min_n > 0:
        raw = {"as_of": params["as_of"]}
        g_cum = _cross_product_small(ctx, "vintage_by_cohort", raw, lambda r: (r["cohort"], r["mob"]), lambda r: r["cum_known"], min_n)
        g_cur = _cross_product_small(ctx, "vintage_by_cohort", raw, lambda r: (r["cohort"], r["mob"]), lambda r: r["open_known"], min_n)
    for r in rows:
        r["cum_rate"] = ratio(r["cum_events"], r["cum_known"])
        r["cur_rate"] = ratio(r["cur30"], r["open_known"])
        r["suppressed_cum"] = r["cum_known"] < min_n or (r["cohort"], r["mob"]) in g_cum
        r["suppressed_cur"] = r["open_known"] < min_n or (r["cohort"], r["mob"]) in g_cur
        if r["suppressed_cum"]:   # counts are nulled too, so no output path (UI/API/workbench/report) can rebuild them
            r.update(cum_rate=None, cum_events=None, cum_known=None, cum_unknown=None, cum_closed=None)
        if r["suppressed_cur"]:
            r.update(cur_rate=None, cur30=None, open_known=None)
    return rows, params


ROLL_STATES = ["CURRENT", "1-29", "30-59", "60-89", "90+", "UNKNOWN"]
ROLL_DEST = ["CURRENT", "1-29", "30-59", "60-89", "90+", "CLOSED", "CHARGED_OFF", "UNKNOWN"]
_SEVERITY = {"CURRENT": 0, "1-29": 1, "30-59": 2, "60-89": 3, "90+": 4, "CHARGED_OFF": 5}


def roll_rate(ctx, obs_month=None, product="ALL", min_n=None):
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "roll_rate", {"obs_month": obs_month, "product": product})
    guard = set()
    if product == "ALL" and min_n > 0:
        guard = _cross_product_small(ctx, "roll_rate", {"obs_month": params["obs_month"]}, lambda r: r["from_state"],
                                     lambda r: r["accounts"], min_n)
    counts = {(r["from_state"], r["to_state"]): r["accounts"] for r in rows}
    matrix = []
    worse = total_known_from = 0
    for f in ROLL_STATES:
        total = sum(counts.get((f, t), 0) for t in ROLL_DEST)
        if total == 0:
            continue
        sup = total < min_n or f in guard
        cells = []
        for t in ROLL_DEST:
            c = counts.get((f, t), 0)
            cells.append({"to": t, "count": None if sup else c, "pct": None if sup else ratio(c, total)})
        row_sum = None if sup else sum((x["pct"] or 0) for x in cells)
        matrix.append({"from": f, "total": None if sup else total, "suppressed": sup, "cells": cells, "row_sum": row_sum})
        if sup:
            continue   # suppressed rows never feed the aggregate KPIs below (they would be recoverable by subtraction)
        if f in _SEVERITY:
            for t in ROLL_DEST:
                if t in _SEVERITY:
                    total_known_from += counts.get((f, t), 0)
                    if _SEVERITY[t] > _SEVERITY[f]:
                        worse += counts.get((f, t), 0)
    shown = {m["from"] for m in matrix if not m["suppressed"]}
    delinquent_from = [f for f in ("1-29", "30-59", "60-89", "90+") if f in shown]
    excluded_rows = [m["from"] for m in matrix if m["suppressed"]]
    cured = sum(counts.get((f, "CURRENT"), 0) for f in delinquent_from)
    delinquent_known = sum(counts.get((f, t), 0) for f in delinquent_from for t in ROLL_DEST if t != "UNKNOWN")
    delinquent_unknown = sum(counts.get((f, "UNKNOWN"), 0) for f in delinquent_from)
    cure_sup = delinquent_known < min_n
    cure = {"cured": None if cure_sup else cured, "denominator": None if cure_sup else delinquent_known,
            "unknown": None if cure_sup else delinquent_unknown,
            "rate": None if cure_sup else ratio(cured, delinquent_known), "suppressed": cure_sup,
            "ci": (None, None) if cure_sup else wilson(cured, delinquent_known)}
    det_sup = total_known_from < min_n
    deterioration = {"worse": None if det_sup else worse, "denominator": None if det_sup else total_known_from,
                     "rate": None if det_sup else ratio(worse, total_known_from), "suppressed": det_sup,
                     "ci": (None, None) if det_sup else wilson(worse, total_known_from)}
    return {"matrix": matrix, "cure": cure, "deterioration": deterioration, "dest": ROLL_DEST,
            "excluded_rows": excluded_rows}, params


def segments(ctx, dimension="product", product="ALL", as_of=None, min_n=None):
    """Group event rate with primary (n<min), complementary and differencing suppression."""
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    if product not in PRODUCTS:
        raise AppError(400, "INVALID_PRODUCT", "產品參數不正確。")
    _, rows, params = execute(ctx, "group_event_rate", {"dimension": dimension, "as_of": as_of})
    cells = {}
    for r in rows:
        cells.setdefault(r["group_key"], {})[r["product"]] = (r["n"], r["events"])

    def view(prod):
        rows_v = []
        for g, byprod in sorted(cells.items()):
            if prod == "ALL":
                n = sum(v[0] for v in byprod.values())
                ev = sum(v[1] for v in byprod.values())
                diff_guard = False
            else:
                n, ev = byprod.get(prod, (0, 0))
                diff_guard = any(0 < v[0] < min_n for v in byprod.values())
            if n == 0:
                continue
            reason = "MIN_N" if n < min_n else ("DIFFERENCING_GUARD" if diff_guard else None)
            rows_v.append({"group_key": g, "label": g.split(":", 1)[-1], "n": n, "events": ev, "suppressed": reason})
        complementary(rows_v)
        return rows_v

    def complementary(rows_v):
        # one hidden cell + visible total => derivable, so hide the next smallest
        hidden = [r for r in rows_v if r["suppressed"]]
        visible = sorted([r for r in rows_v if not r["suppressed"]], key=lambda r: r["n"])
        if len(hidden) == 1 and visible:
            visible[0]["suppressed"] = "COMPLEMENTARY"

    out = view(product)
    prod_tot = {}
    for byprod in cells.values():
        for p_, (n_, _) in byprod.items():
            prod_tot[p_] = prod_tot.get(p_, 0) + n_
    small_product = any(0 < v < min_n for v in prod_tot.values())
    if product != "ALL" and small_product:
        # a product-filtered view would expose its own total (baseline); with a 1..min_n-1 product present,
        # ALL minus the other product baselines would recover it, so the whole product view is withheld
        for r in out:
            r["suppressed"] = r["suppressed"] or "DIFFERENCING_GUARD"
    if product != "ALL":
        # Coordinate across product views: a group hidden in ANY product view is hidden in every product view,
        # otherwise ALL totals minus another product's visible cell recover it (analyst review 2026-11-29).
        real = sorted({p for byprod in cells.values() for p in byprod})
        union = {r["group_key"] for p in [*real, "ALL"] for r in view(p) if r["suppressed"]}
        for r in out:
            if r["group_key"] in union and not r["suppressed"]:
                r["suppressed"] = "COMPLEMENTARY"
        complementary(out)
    total_n = sum(r["n"] for r in out)
    total_ev = sum(r["events"] for r in out)
    base_rate = ratio(total_ev, total_n)
    for r in out:
        if r["suppressed"]:
            r.update({"n_display": f"<{min_n}" if r["suppressed"] == "MIN_N" else "抑制", "events": None, "rate": None,
                      "ci_low": None, "ci_high": None, "pp_diff": None, "rel": None})
            r["n"] = None
            continue
        rate = ratio(r["events"], r["n"])
        lo, hi = wilson(r["events"], r["n"])
        r.update({"n_display": f"{r['n']:,}", "rate": rate, "ci_low": lo, "ci_high": hi,
                  "pp_diff": None if base_rate is None or rate is None else (rate - base_rate) * 100,
                  "rel": None if not base_rate or rate is None else rate / base_rate})
    # Statistical qualification (visible groups only; every input is already shown, so nothing new is revealed):
    # each group vs the rest (two-proportion z-test), Benjamini-Hochberg q-values across groups, and an overall
    # chi-square test of whether the groups differ at all.
    from . import stats as ST
    vis = [r for r in out if not r["suppressed"]]
    for r in vis:
        t = ST.two_proportions(r["events"], r["n"], total_ev - r["events"], total_n - r["n"]) if total_n - r["n"] > 0 else None
        r["p_value"] = t["p"] if t else None
    tested = [r for r in vis if r["p_value"] is not None]
    for r, q in zip(tested, ST.benjamini_hochberg([r["p_value"] for r in tested]), strict=True):
        r["q_value"] = q
        r["significant"] = q < 0.05
    overall = ST.chi_square_groups([(r["events"], r["n"]) for r in vis]) if len(vis) >= 2 else None
    params["product"] = product
    if product != "ALL" and small_product:
        total_n = total_ev = None
        base_rate = None
    return {"rows": out, "baseline": {"n": total_n, "events": total_ev, "rate": base_rate},
            "dimension_label": GROUP_EXPRS[dimension][0], "min_n": min_n, "chi2": overall}, params


def data_quality(ctx, as_of=None, min_n=None):
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "data_quality", {"as_of": as_of})
    for r in rows:
        r["rate"] = ratio(r["numerator"], r["denominator"])
        r["suppressed"] = 0 < (r["denominator"] or 0) < min_n
        if r["suppressed"]:   # small product sizes are hidden elsewhere; the quality page must not reveal them
            r["numerator"] = r["denominator"] = r["rate"] = None
    return rows, params


def dbr_stress(ctx, income_shock="0", rate_shock="0", as_of=None, min_n=None):
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "dbr_stress", {"income_shock": income_shock, "rate_shock": rate_shock, "as_of": as_of})
    for r in rows:
        valid = r["n"] - r["na_income"]
        r["valid"] = valid
        r["suppressed"] = valid < min_n
        for k in ("dbr_over", "dsr_over", "dbr_s_over", "dsr_s_over"):
            r[k + "_share"] = None if r["suppressed"] else ratio(r[k], valid)
        if r["suppressed"]:
            for k in ("dbr_median", "dbr_p90", "dsr_median", "dsr_p90", "dbr_s_median", "dbr_s_p90", "dsr_s_median", "dsr_s_p90"):
                r[k] = None
        r["na_share"] = ratio(r["na_income"], r["n"])
        r["label"] = r["band"].split(":", 1)[-1] if r["band"] != "ALL" else "全部客戶"
    # Complementary suppression across income bands: with exactly one hidden band (with customers), ALL minus the
    # visible bands would reveal its over-threshold counts, so the next smallest visible band is hidden too.
    bands = [r for r in rows if r["band"] != "ALL" and r["valid"] > 0]
    hidden = [r for r in bands if r["suppressed"]]
    visible = sorted((r for r in bands if not r["suppressed"]), key=lambda r: r["valid"])
    if len(hidden) == 1 and visible:
        v = visible[0]
        v["suppressed"] = True
        for k in ("dbr_over", "dsr_over", "dbr_s_over", "dsr_s_over"):
            v[k + "_share"] = None
        for k in ("dbr_median", "dbr_p90", "dsr_median", "dsr_p90", "dbr_s_median", "dbr_s_p90", "dsr_s_median", "dsr_s_p90"):
            v[k] = None
    for r in rows:   # raw outcome counts never leave the engine for suppressed rows (UI, API, workbench, reports)
        if r["suppressed"]:
            for k in ("dbr_over", "dsr_over", "dbr_s_over", "dsr_s_over", "na_debt"):
                if k in r:
                    r[k] = None
    return rows, params


def first_payment_default(ctx, product="ALL", as_of=None, min_n=None):
    """M11 proxy by origination cohort (product filter applied in SQL)."""
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    _, rows, params = execute(ctx, "first_payment_default", {"product": product, "as_of": as_of})
    guard = set()
    if product == "ALL" and min_n > 0:   # the ALL query already returns one row per (cohort, product)
        guard = {r["cohort"] for r in rows if 0 < r["eligible"] < min_n}
    by = {}
    for r in rows:
        a = by.setdefault(r["cohort"], {"cohort": r["cohort"], "loans": 0, "eligible": 0, "events": 0, "unknown": 0, "immature": 0})
        for k in ("loans", "eligible", "events", "unknown", "immature"):
            a[k] += r[k]
    out = []
    for c in sorted(by):
        a = by[c]
        a["suppressed"] = a["eligible"] < min_n or c in guard
        a["rate"] = None if a["suppressed"] else ratio(a["events"], a["eligible"])
        a["ci"] = (None, None) if a["suppressed"] else wilson(a["events"], a["eligible"])
        out.append(a)
    for a in out:   # events of a suppressed cohort are never exposed (UI, API, workbench, reports)
        if a["suppressed"]:
            a["events"] = None
            if a["eligible"] > 0:   # loans = eligible + unknown + immature, so these would rebuild a 1..min_n-1 eligible
                a["unknown"] = a["immature"] = None
    shown = [a for a in out if not a["suppressed"]]
    tot_e = sum(a["eligible"] for a in shown)      # totals over visible cohorts only: no recovery by subtraction
    tot_ev = sum(a["events"] for a in shown)
    return {"rows": out, "total": {"eligible": tot_e, "events": tot_ev, "rate": ratio(tot_ev, tot_e) if tot_e >= min_n else None,
                                   "excluded_cohorts": len(out) - len(shown),
                                   "unknown": sum(a["unknown"] or 0 for a in shown), "immature": sum(a["immature"] or 0 for a in out)}}, params


def ltv_utilization(ctx, as_of=None):
    _, rows, params = execute(ctx, "ltv_utilization", {"as_of": as_of})
    for r in rows:
        r["over_share"] = ratio(r["over_threshold"], r["n"] - r["na_count"])
        r["suppressed"] = 0 < r["n"] - r["na_count"] < settings.MIN_GROUP_SIZE
        if r["suppressed"]:   # with n=1-2 the median IS an individual loan's LTV / utilisation
            for k in list(r):
                if k not in ("metric", "suppressed", "threshold"):
                    r[k] = None
    return rows, params
