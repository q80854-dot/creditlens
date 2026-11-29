"""Derived, presentation-level analytics built ONLY from the approved-template metric functions in engine.py
(so every number is traceable to an approved query and inherits its suppression rules).
Facts are deterministic templated sentences (no AI, no free-text generation); they describe, not explain."""
from collections import defaultdict
from decimal import Decimal

from django.conf import settings

from . import engine as E

PRODUCTS = ["PERSONAL_LOAN", "CREDIT_CARD", "MORTGAGE"]


def _pp(a, b):
    return None if a is None or b is None else (a - b) * 100


def product_trends(ctx, as_of=None, measure="accounts"):
    labels, series = None, []
    for p in PRODUCTS:
        rows, _ = E.portfolio(ctx, p, as_of)
        if labels is None:
            labels = [r["month"] for r in rows]
        vals = {r["month"]: r[f"rate30_{measure}"] for r in rows}
        series.append((E.PRODUCT_LABELS[p], [vals.get(m) for m in labels]))
    return labels or [], series


def dpd_distribution(by_prod):
    out = []
    for r in by_prod:
        if r.get("suppressed"):
            continue
        k = r["dpd_known_accounts"]
        b = {"CURRENT": k - r["dpd1_accounts"], "1-29": r["dpd1_accounts"] - r["dpd30_accounts"],
             "30-59": r["dpd30_accounts"] - r["dpd60_accounts"], "60-89": r["dpd60_accounts"] - r["dpd90_accounts"], "90+": r["dpd90_accounts"]}
        out.append({"product": r["product"], "label": E.PRODUCT_LABELS.get(r["product"], r["product"]), "known": k,
                    "missing": r["dpd_missing_accounts"], "buckets": b, "shares": {x: E.ratio(v, k) for x, v in b.items()}})
    return out


def vintage_curves(ctx, product="ALL", as_of=None, min_n=None):
    """Cumulative ever-30+ curves aggregated to origination quarter. A quarter's curve is drawn only up to the MOB that
    EVERY cohort month in that quarter has reached, so the curve never changes composition (no artificial drops)."""
    min_n = settings.MIN_GROUP_SIZE if min_n is None else min_n
    rows, params = E.vintage(ctx, product, as_of, min_n=0)
    guard = set()
    if product == "ALL" and min_n > 0:   # cells hidden in the ALL view by the cross-product differencing guard
        guard = E._cross_product_small(ctx, "vintage_by_cohort", {"as_of": params["as_of"]}, lambda r: (r["cohort"], r["mob"]),
                                       lambda r: r["cum_known"], min_n)
    cells = defaultdict(dict)       # quarter -> cohort -> {mob: (events, known)}
    for r in rows:
        q = f"{r['cohort'].year}-Q{(r['cohort'].month - 1) // 3 + 1}"
        cells[q].setdefault(r["cohort"], {})[r["mob"]] = (r["cum_events"], r["cum_known"])
    max_mob = max((r["mob"] for r in rows), default=0)
    mobs = list(range(max_mob + 1))
    series, counts = [], {}
    for q in sorted(cells):
        common = min(max(c) for c in cells[q].values())      # MOB reached by every cohort of the quarter
        vals, cnt = [], []
        for m in mobs:
            if m > common:
                vals.append(None)
                cnt.append(None)
                continue
            ev = sum(c[m][0] for c in cells[q].values())
            kn = sum(c[m][1] for c in cells[q].values())
            # The monthly heat map hides cohort-months with known < min_n. If those hidden cells together are small,
            # quarter total minus the visible months would reveal them, so the quarter point is withheld too.
            hidden_kn = sum(c[m][1] for c in cells[q].values() if 0 < c[m][1] < min_n)
            guarded = any((coh, m) in guard for coh in cells[q])
            ok = kn >= min_n and (hidden_kn == 0 or hidden_kn >= min_n) and not guarded
            vals.append(E.ratio(ev, kn) if ok else None)
            cnt.append((ev, kn) if ok else None)
        series.append((q, vals))
        counts[q] = cnt
    return mobs, series, counts


def peer_reference(series, name, counts=None, min_peers=2):
    """The OTHER quarters at the same MOB: pooled rate (sum events / sum known) when counts are given — the same reference
    the formal test uses — else the mean of their rates. At least `min_peers` quarters are required."""
    out = []
    for i in range(len(series[0][1]) if series else 0):
        peers = [(n, v[i]) for n, v in series if n != name and v[i] is not None]
        if len(peers) < min_peers:
            out.append(None)
        elif counts:
            cs = [counts[n][i] for n, _ in peers if counts.get(n) and counts[n][i] is not None]
            ev, kn = sum(c[0] for c in cs), sum(c[1] for c in cs)
            out.append(E.ratio(ev, kn) if kn else None)
        else:
            out.append(sum(v for _, v in peers) / len(peers))
    return out


def most_deviating(series, counts, min_events=5):
    """Descriptive screen: for each quarter, the largest (Wilson 95% LOWER bound - peer mean) over all comparable MOBs
    with >= min_events events. Returns (quarter, point-estimate gap, mob) of the largest positive margin, else (None, None, None).
    Many MOBs/quarters are compared, so this is a screening aid with multiple-comparison risk, not a statistical test."""
    best, best_margin, gap, at = None, 1e-9, None, None
    for name, vals in series:
        ref = peer_reference(series, name, counts)
        for i, (x, r) in enumerate(zip(vals, ref, strict=True)):
            if x is None or r is None or counts[name][i] is None:
                continue
            ev, kn = counts[name][i]
            if ev < min_events:
                continue
            lo, _ = E.wilson(ev, kn)
            if lo - float(r) > best_margin:
                best, best_margin, gap, at = name, lo - float(r), x - r, i
    return best, gap, at


def roll_trend(ctx, product="ALL"):
    out = []
    for t in ctx.months[:-1]:
        res, _ = E.roll_rate(ctx, t, product)
        cnt = {(m["from"], c["to"]): (c["count"] or 0) for m in res["matrix"] if not m["suppressed"] for c in m["cells"]}
        cur_known = sum(v for (f, to), v in cnt.items() if f == "CURRENT" and to != "UNKNOWN")
        cur_bad = sum(v for (f, to), v in cnt.items() if f == "CURRENT" and to in ("1-29", "30-59", "60-89", "90+", "CHARGED_OFF"))
        e_known = sum(v for (f, to), v in cnt.items() if f == "30-59" and to != "UNKNOWN")
        e_bad = sum(v for (f, to), v in cnt.items() if f == "30-59" and to in ("60-89", "90+", "CHARGED_OFF"))
        min_n = settings.MIN_GROUP_SIZE
        shown = {m["from"] for m in res["matrix"] if not m["suppressed"]}
        cur_known = cur_known if "CURRENT" in shown else None     # suppressed rows are shown as "<30", never as 0
        e_known = e_known if "30-59" in shown else None
        out.append({"month": t, "next": res["cure"], "current_to_delinquent": E.ratio(cur_bad, cur_known) if (cur_known or 0) >= min_n else None,
                    "cure": res["cure"]["rate"], "early_to_late": E.ratio(e_bad, e_known) if (e_known or 0) >= min_n else None,
                    "deterioration": res["deterioration"]["rate"], "current_n": cur_known, "early_n": e_known})
    return out


def segment_trend(ctx, dimension, product="ALL", n_months=6):
    months = ctx.months[-n_months:]
    groups, table = [], {}
    for m in months:
        res, _ = E.segments(ctx, dimension, product, m)
        for r in res["rows"]:
            if r["label"] not in groups:
                groups.append(r["label"])
            table[(r["label"], m)] = r["rate"]
    groups.sort()
    return months, [(g, [table.get((g, m)) for m in months]) for g in groups]


def group_history(ctx, product, cohort_quarter=None):
    """Monthly 30+ account rate for one product (optionally one origination quarter) — used by alert drill-down."""
    min_n = settings.MIN_GROUP_SIZE
    out = []
    for m in ctx.months:
        _, rows, _ = E.execute(ctx, "group_event_rate", {"dimension": "cohort_quarter", "as_of": m})
        n = ev = 0
        sizes = {}
        for r in rows:
            if r["product"] == product and (cohort_quarter in (None, "ALL") or r["group_key"] == cohort_quarter):
                n += r["n"]
                ev += r["events"]
            if cohort_quarter in (None, "ALL") or r["group_key"] == cohort_quarter:
                sizes[r["product"]] = sizes.get(r["product"], 0) + r["n"]
        guarded = any(0 < v < min_n for v in sizes.values())     # same differencing guard as the segment pages
        ok = n >= min_n and not guarded
        out.append({"month": m, "n": n if ok else None, "events": ev if ok else None, "rate": E.ratio(ev, n) if ok else None})
    return out


def key_facts(ctx, product="ALL", as_of=None):
    """Deterministic, templated descriptive statements with their metric id and source page."""
    facts = []
    rows, params = E.portfolio(ctx, product, as_of)
    if len(rows) >= 2:
        cur, prev = rows[-1], rows[-2]
        from . import summary as S
        dq, _ = E.data_quality(ctx, params["as_of"])
        gap = max(S.month_gap(dq, cur["month"]) or 0, S.month_gap(dq, prev["month"]) or 0)
        if gap > Decimal("0.01"):
            facts.append({"metric": "M01", "link": "/analytics/quality", "level": "warn",
                          "text": f"在外餘額月變動不比較：近兩個月有 {gap * 100:.2f}% 的帳戶缺資料，月變動會失真。"})
        elif prev["open_balance"] and cur["open_balance"] is not None:
            chg = (cur["open_balance"] - prev["open_balance"]) / prev["open_balance"] * 100
            facts.append({"metric": "M01", "link": "/portfolio", "level": "info",
                          "text": f"在外餘額較前月 {'增加' if chg >= 0 else '減少'} {abs(chg):.2f}%（{cur['month']:%Y-%m}）。"})
        d = _pp(cur["rate30_accounts"], prev["rate30_accounts"])
        last3 = [r["rate30_accounts"] for r in rows[-4:-1] if r["rate30_accounts"] is not None]
        avg3 = sum(last3) / len(last3) if last3 else None
        if d is not None:
            lvl = "warn" if d >= 0.5 else "info"
            facts.append({"metric": "M02", "link": "/portfolio", "level": lvl,
                          "text": f"30+ DPD 件數比率 {cur['rate30_accounts'] * 100:.2f}%，較前月 {d:+.2f} pp"
                                  + (f"，較前 3 月平均 {_pp(cur['rate30_accounts'], avg3):+.2f} pp。" if avg3 is not None else "。")})
    by_prod, _ = E.dpd_by_product(ctx, params["as_of"])
    ranked = sorted([r for r in by_prod if r["rate30_accounts"] is not None], key=lambda r: r["rate30_accounts"], reverse=True)
    if ranked:
        w = ranked[0]
        facts.append({"metric": "M02", "link": f"/portfolio?product={w['product']}", "level": "info",
                      "text": f"30+ DPD 件數比率最高的產品為 {E.PRODUCT_LABELS[w['product']]}（{w['rate30_accounts'] * 100:.2f}%，"
                              f"n={w['dpd_known_accounts']:,}）。"})
    seg, _ = E.segments(ctx, "cohort_quarter", product, params["as_of"])
    vis = [r for r in seg["rows"] if not r["suppressed"] and r["pp_diff"] is not None]
    if vis:
        top = max(vis, key=lambda r: r["pp_diff"])
        if top["pp_diff"] > 0 and top["ci_low"] is not None and seg["baseline"]["rate"] is not None and top["ci_low"] > float(seg["baseline"]["rate"]):
            facts.append({"metric": "M12", "link": f"/analytics/segments?dimension=cohort_quarter&product={product}", "level": "warn",
                          "text": f"撥款季別 {top['label']} 的 30+ 事件率 {top['rate'] * 100:.2f}%（n={top['n']:,}，95% CI "
                                  f"{top['ci_low'] * 100:.2f}–{top['ci_high'] * 100:.2f}%），高於基準 {top['pp_diff']:.2f} pp，"
                                  f"信賴區間下限仍高於基準。建議至 Vintage 檢視該批次曲線。"})
    fpd, _ = E.first_payment_default(ctx, product, params["as_of"])
    if fpd["total"]["rate"] is not None:
        facts.append({"metric": "M11", "link": f"/analytics/vintage?product={product}#fpd", "level": "info",
                      "text": f"首期逾期 proxy {fpd['total']['rate'] * 100:.2f}%（{fpd['total']['events']:,}/{fpd['total']['eligible']:,}；"
                              f"觀察窗不完整 {fpd['total']['unknown']:,} 筆另計）。"})
    dq, _ = E.data_quality(ctx, params["as_of"])
    recent = [r for r in dq if r["metric"] == "missing_month_after_open" and r["month"] in ctx.months[-3:] and r["rate"] is not None
              and (r["denominator"] or 0) >= 100]
    if recent:
        worst = max(recent, key=lambda r: r["rate"])
        if worst["rate"] > Decimal("0.02"):
            facts.append({"metric": "M13", "link": "/analytics/quality", "level": "warn" if worst["rate"] > Decimal("0.05") else "info",
                          "text": f"資料品質：{E.PRODUCT_LABELS[worst['product']]} {worst['month']:%Y-%m} 缺月率 {worst['rate'] * 100:.2f}%"
                                  f"（{worst['numerator']:,}/{worst['denominator']:,}），相關比率請審慎解讀。"})
    return facts


def deviation_test(series, counts, name, mob_index):
    """Formal test for the batch flagged by most_deviating: the quarter's cumulative events/known at that MOB vs the
    pooled other quarters at the same MOB (two-proportion z-test), with a Benjamini-Hochberg q-value computed over
    every quarter x MOB comparison that the screen considered (so the multiple comparisons are paid for)."""
    from . import stats as ST
    tests = []
    for qname, _ in series:
        for i, c in enumerate(counts.get(qname) or []):
            if c is None or c[0] < 5:
                continue
            peers = [counts[o][i] for o, _ in series if o != qname and counts.get(o) and counts[o][i] is not None]
            pe, pn = sum(p[0] for p in peers), sum(p[1] for p in peers)
            if pn <= 0:
                continue
            t = ST.two_proportions(c[0], c[1], pe, pn)
            tests.append(((qname, i), t))
    if not tests:
        return None
    qs = ST.benjamini_hochberg([t["p"] for _, t in tests])
    for (key, t), q in zip(tests, qs, strict=True):
        if key == (name, mob_index):
            return {**t, "q": q, "m": len(tests)}
    return None
