"""Plain-language executive summary ("主管摘要").

Deterministic, templated sentences built only from the same suppression-aware engine functions the analysis pages use,
so every number here can be traced to an analysis page. Descriptive only: no causal claims, no credit decisions,
no individual-level output. Display thresholds for words such as "上升" are explicit constants below.
"""
from decimal import Decimal

from django.conf import settings

from . import engine as E
from . import stats as ST

FLAT_PP = Decimal("0.10")      # |change| below this (percentage points) is described as "持平"
WATCH_PP = Decimal("0.30")     # rise at or above this is described as "明顯上升"


def _d(v):
    return None if v is None else Decimal(str(v))


def per100(rate, unit="戶"):
    """0.0254 -> '每 100 戶約有 2.5 戶'. The unit most people can picture without knowing what a 'rate' is."""
    if rate is None:
        return "樣本不足，不顯示"
    x = _d(rate) * 100
    if x == 0:
        return f"每 100 {unit}中 0 {unit}"
    if x < Decimal("0.1"):
        return f"每 1,000 {unit}約有 {x * 10:.1f} {unit}"
    return f"每 100 {unit}約有 {x:.1f} {unit}"


def pct(rate, digits=2):
    return "N/A" if rate is None else f"{_d(rate) * 100:.{digits}f}%"


def yi(amount):
    return "N/A" if amount is None else f"{_d(amount) / Decimal(100_000_000):,.2f} 億元"


def trend_word(change_pp, higher_is_worse=True):
    """(word, tone): tone is 'bad' | 'good' | 'flat' and is always rendered with text, never colour alone."""
    if change_pp is None:
        return "無法比較", "flat"
    c = _d(change_pp)
    if abs(c) < FLAT_PP:
        return "大致持平", "flat"
    worse = (c > 0) == higher_is_worse
    if worse:
        return ("明顯變差" if abs(c) >= WATCH_PP else "略為變差"), "bad"
    return ("明顯改善" if abs(c) >= WATCH_PP else "略為改善"), "good"


def change_words(cur, prev):
    """(word, tone, change_pp, test) for this month vs last month's 30+ account rate. The wording follows a two-proportion
    test: a change within sampling noise is described as such, never as "明顯"."""
    d = _pp(cur["rate30_accounts"], prev["rate30_accounts"] if prev else None)
    mom = None
    if prev and prev.get("dpd_known_accounts") and cur.get("dpd_known_accounts"):
        mom = ST.two_proportions(cur["dpd30_accounts"], cur["dpd_known_accounts"], prev["dpd30_accounts"], prev["dpd_known_accounts"])
    if mom is None:
        w, t = trend_word(d)
    elif mom["p"] >= 0.05:
        w, t = ("略升" if d > 0 else "略降" if d < 0 else "持平") + "，但統計上不顯著", "flat"
    else:
        w, t = ("顯著變差", "bad") if d > 0 else ("顯著改善", "good")
    return w, t, d, mom


def _pp(a, b):
    return None if a is None or b is None else (_d(a) - _d(b)) * 100


def build(ctx, as_of=None):
    rows, params = E.portfolio(ctx, "ALL", as_of)
    rows = [r for r in rows if not r.get("suppressed")]
    if not rows:
        return {"empty": True, "params": params}
    cur = rows[-1]
    prev = rows[-2] if len(rows) >= 2 else None
    last3 = [r["rate30_accounts"] for r in rows[-4:-1] if r["rate30_accounts"] is not None]
    avg3 = sum(_d(x) for x in last3) / len(last3) if last3 else None
    year_ago = rows[-13] if len(rows) >= 13 else rows[0]

    d_prev = _pp(cur["rate30_accounts"], prev["rate30_accounts"] if prev else None)
    d_avg3 = _pp(cur["rate30_accounts"], avg3)
    d_start = _pp(cur["rate30_accounts"], year_ago["rate30_accounts"])
    bal_chg = None
    if prev and prev["open_balance"]:
        bal_chg = (_d(cur["open_balance"]) - _d(prev["open_balance"])) / _d(prev["open_balance"]) * 100

    # ---- statistical qualification of the headline movements (sampling uncertainty only, not causes)
    tests = []
    mom = None
    if prev and prev["dpd_known_accounts"] and cur["dpd_known_accounts"]:
        mom = ST.two_proportions(cur["dpd30_accounts"], cur["dpd_known_accounts"], prev["dpd30_accounts"], prev["dpd_known_accounts"])
        lo, hi = mom["ci"]
        sig = mom["p"] < 0.05
        tests.append({"q": "本月和上月的差異是真的，還是隨機波動？", "method": "兩比例 z 檢定（差異 95% CI：Newcombe 法）",
                      "result": f"差 {mom['diff'] * 100:+.2f} 個百分點，95% CI {lo * 100:+.2f} ～ {hi * 100:+.2f}；{ST.fmt_p(mom['p'])}",
                      "verdict": "統計上顯著" if sig else "不顯著",
                      "meaning": ("信賴區間不含 0：以這麼多帳戶來看，差異不太可能只是隨機波動。" if sig
                                  else "信賴區間包含 0：這個變化可能只是隨機波動，不宜過度解讀。"), "sig": sig})
    word_prev, tone_prev, _, _ = change_words(cur, prev)   # wording follows the significance test
    last12 = [r["rate30_accounts"] for r in rows[-12:]]
    mk = ST.mann_kendall(last12)
    if mk:
        sig = mk["p"] < 0.05
        tests.append({"q": f"近 {mk['n']} 個月是否有持續的趨勢？", "method": "Mann-Kendall 趨勢檢定＋Sen 斜率（不假設常態分布）",
                      "result": f"方向：{mk['direction']}；Sen 斜率每月 {mk['sen_slope'] * 100:+.3f} 個百分點；{ST.fmt_p(mk['p'])}",
                      "verdict": f"顯著{mk['direction']}" if sig else "無顯著趨勢",
                      "meaning": (f"不是單月偶然：多數月份都比之前的月份{'高' if mk['s'] > 0 else '低'}，趨勢在統計上成立。" if sig
                                  else "各月高低交錯，看不出穩定方向。"), "sig": sig})
    pc = ST.p_chart([r["dpd30_accounts"] for r in rows], [r["dpd_known_accounts"] for r in rows])
    if pc:
        last_i = len(rows) - 1
        sigs = [k for i, k in pc["signals"] if i == last_i]
        names = {"above": "超出管制上限（3σ）", "below": "低於管制下限（3σ）", "run_above": "連續 8 個月高於平均",
                 "run_below": "連續 8 個月低於平均", "trend_up": "連續 6 個月上升"}
        lp = pc["points"][last_i]
        tests.append({"q": "最新月份是否超出「正常波動範圍」？", "method": "p 管制圖（Shewhart，管制界限 = 平均 ± 3 標準差）",
                      "result": f"本月 {pct(lp['p'])}；平均 {pct(pc['centre'])}；管制界限 {pct(lp['lcl'])} ～ {pct(lp['ucl'])}",
                      "verdict": "、".join(names[k] for k in sigs) if sigs else "在正常波動範圍內",
                      "meaning": ("出現管制圖訊號：變化超出單純隨機波動能解釋的範圍，值得追查。" if sigs
                                  else "本月數值仍在依樣本數計算的 ±3σ 範圍內。"), "sig": bool(sigs)})

    # where is it concentrated? products (suppression-aware) and origination quarters per product
    by_prod, _ = E.dpd_by_product(ctx, params["as_of"])
    prods = sorted([r for r in by_prod if not r.get("suppressed") and r["rate30_accounts"] is not None],
                   key=lambda r: r["rate30_accounts"], reverse=True)
    hot_groups = []
    for p in E.PRODUCTS[1:]:
        seg, _ = E.segments(ctx, "cohort_quarter", p, params["as_of"])
        base = seg["baseline"]["rate"]
        for g in seg["rows"]:
            if g["suppressed"] or g["ci_low"] is None or base is None or g["pp_diff"] is None:
                continue
            # significant after Benjamini-Hochberg correction AND lower 95% bound above the product's own baseline
            if g.get("significant") and g["ci_low"] > base and g["pp_diff"] > 0:
                hot_groups.append({"product": p, "label": E.PRODUCT_LABELS[p], "group": g["label"], "rate": g["rate"],
                                   "n": g["n"], "events": g["events"], "base": base, "pp": g["pp_diff"], "rel": g["rel"], "q": g["q_value"]})
    hot_groups.sort(key=lambda g: g["pp"], reverse=True)

    # movement between states last month -> this month
    roll, _ = E.roll_rate(ctx, prev["month"] if prev else None, "ALL") if prev else ({"cure": {}, "deterioration": {}}, None)
    cure = roll["cure"].get("rate")
    worse = roll["deterioration"].get("rate")

    # data quality caveats (latest 3 months)
    dq, _ = E.data_quality(ctx, params["as_of"])
    recent = {r["month"] for r in rows[-3:]}
    gaps = sorted([r for r in dq if r["metric"] == "missing_month_after_open" and r["month"] in recent and r["rate"] is not None
                   and r["denominator"] >= settings.MIN_GROUP_SIZE], key=lambda r: r["rate"], reverse=True)
    worst_gap = gaps[0] if gaps else None
    income = next((r for r in dq if r["metric"] == "income_missing_or_zero"), None)

    # sentences
    headline = [
        f"截至 {cur['month'].year} 年 {cur['month'].month} 月底，在外放款（OPEN 本金）{yi(cur['open_balance'])}，共 {cur['open_accounts']:,} 戶"
        + (f"，比上月{'增加' if bal_chg >= 0 else '減少'} {abs(bal_chg):.1f}%" if bal_chg is not None else "") + "。",
        f"逾期 30 天以上：{per100(cur['rate30_accounts'])}（{pct(cur['rate30_accounts'])}），與上月相比{word_prev}"
        + (f"（{d_prev:+.2f} 個百分點" + (f"，{ST.fmt_p(mom['p'])}" if mom else "") + "）" if d_prev is not None else "") + "。",
    ]
    if mk and mk["p"] < 0.05:
        headline.append(f"從近 {mk['n']} 個月看，逾期比率有統計上顯著的{mk['direction']}趨勢（Mann-Kendall {ST.fmt_p(mk['p'])}），"
                        f"平均每月約 {abs(mk['sen_slope']) * 100:.2f} 個百分點。")
    if hot_groups:
        g = hot_groups[0]
        headline.append(f"問題最集中在「{g['label']} {g['group']} 撥款」這批客戶：{per100(g['rate'])}，"
                        f"是同產品平均（{pct(g['base'])}）的 {g['rel']:.1f} 倍；經多重比較校正後仍顯著（{ST.fmt_p(g['q']).replace('p', 'q', 1)}），不太可能是抽樣誤差。")
    elif prods:
        headline.append(f"逾期比率最高的產品是{E.PRODUCT_LABELS[prods[0]['product']]}（{pct(prods[0]['rate30_accounts'])}），"
                        "但沒有任何撥款批次明顯高於同產品平均。")
    if worst_gap and worst_gap["rate"] > Decimal("0.05"):
        headline.append(f"資料提醒：{E.PRODUCT_LABELS.get(worst_gap['product'], worst_gap['product'])} {worst_gap['month']:%Y-%m} "
                        f"有 {pct(worst_gap['rate'])} 的帳戶當月沒有資料，這部分已另列為「未知」，相關數字請保守解讀。")

    cards = [
        {"q": "規模有多大？", "a": yi(cur["open_balance"]), "sub": f"{cur['open_accounts']:,} 戶仍在還款中",
         "explain": "所有尚未結清、未轉銷帳戶的本金餘額加總。" + (f"比上月{'增加' if bal_chg >= 0 else '減少'} {abs(bal_chg):.1f}%。" if bal_chg is not None else ""),
         "link": "/portfolio"},
        {"q": "逾期有多嚴重？", "a": per100(cur["rate30_accounts"]), "sub": f"逾期 30 天以上占 {pct(cur['rate30_accounts'])}",
         "explain": f"與上月相比{word_prev}" + (f"（{d_prev:+.2f} 個百分點）" if d_prev is not None else "")
         + (f"；與近 3 個月平均相比 {d_avg3:+.2f} 個百分點。" if d_avg3 is not None else "。"),
         "tone": tone_prev, "word": word_prev, "link": "/portfolio"},
        {"q": "問題集中在哪裡？",
         "a": f"{hot_groups[0]['label']} {hot_groups[0]['group']}" if hot_groups else (E.PRODUCT_LABELS[prods[0]['product']] if prods else "—"),
         "sub": (f"{per100(hot_groups[0]['rate'])}，為同產品平均 {hot_groups[0]['rel']:.1f} 倍" if hot_groups
                 else "沒有明顯異常的撥款批次"),
         "explain": "以撥款季別分組比較；只列出差距大到不是抽樣誤差（95% 信賴區間下限仍高於平均）的批次。",
         "link": (f"/analytics/vintage?product={hot_groups[0]['product']}" if hot_groups else "/analytics/segments")},
        {"q": "數字可以相信嗎？",
         "a": "大致可信" if not worst_gap or worst_gap["rate"] <= Decimal("0.05") else "需保守解讀",
         "sub": (f"最近 3 個月最高缺漏 {pct(worst_gap['rate'])}" if worst_gap else "最近 3 個月無明顯缺漏"),
         "explain": "缺資料的月份不會被當成「正常繳款」，而是另列「未知」，避免把風險算低。"
                    + (f"收入缺漏或為 0 的客戶占 {pct(income['rate'])}，這些客戶不計算負債比。" if income and income["rate"] is not None else ""),
         "tone": "flat" if not worst_gap or worst_gap["rate"] <= Decimal("0.05") else "bad", "link": "/analytics/quality"},
    ]

    table = [
        {"item": "逾期 30 天以上（件數比率）", "now": pct(cur["rate30_accounts"]), "vs": f"上月 {pct(prev['rate30_accounts']) if prev else 'N/A'}",
         "meaning": f"{per100(cur['rate30_accounts'])}已逾期一個月以上；{word_prev}。", "link": "/portfolio"},
        {"item": "逾期 90 天以上（較嚴重）", "now": pct(cur["rate90_accounts"]), "vs": f"上月 {pct(prev['rate90_accounts']) if prev else 'N/A'}",
         "meaning": f"{per100(cur['rate90_accounts'])}已逾期三個月以上，收回難度較高。", "link": "/portfolio"},
        {"item": "逾期金額占比（以金額計）", "now": pct(cur["rate30_balance"]), "vs": f"件數比率 {pct(cur['rate30_accounts'])}",
         "meaning": ("金額比率低於件數比率：逾期的多是金額較小的帳戶。" if cur["rate30_balance"] is not None and cur["rate30_accounts"] is not None
                     and cur["rate30_balance"] < cur["rate30_accounts"] else "金額比率高於或接近件數比率：逾期帳戶金額不小，影響較大。"),
         "link": "/portfolio?measure=balance"},
        {"item": "狀態比上月變差的帳戶", "now": pct(roll["deterioration"].get("rate")) if worse is not None else "N/A",
         "vs": "上月與本月狀態都已知的帳戶", "meaning": f"{per100(worse)}比上月更差（正常→逾期，或逾期天數加深、轉銷）。" if worse is not None else "樣本不足。",
         "link": "/analytics/roll-rate"},
        {"item": "逾期後恢復正常（Cure rate）", "now": pct(cure) if cure is not None else "N/A", "vs": "上月逾期且本月狀態已知的帳戶",
         "meaning": f"上月逾期的客戶中，{per100(cure, '人')}本月已繳回正常；越高越好。" if cure is not None else "樣本不足。",
         "link": "/analytics/roll-rate"},
    ]
    if hot_groups:
        for g in hot_groups[:3]:
            table.append({"item": f"{g['label']} {g['group']} 撥款批次", "now": pct(g["rate"]), "vs": f"同產品平均 {pct(g['base'])}",
                          "meaning": f"高出 {g['pp']:.2f} 個百分點（{g['rel']:.1f} 倍），樣本 {g['n']:,} 戶；描述現象，不代表原因。",
                          "link": f"/analytics/vintage?product={g['product']}"})

    return {"empty": False, "params": params, "as_of": cur["month"], "headline": headline, "cards": cards, "table": table,
            "hot_groups": hot_groups[:5], "products": prods, "rows": rows, "d_prev": d_prev, "d_start": d_start,
            "year_ago": year_ago, "worst_gap": worst_gap, "tests": tests, "pchart": pc, "d_start_abs": None if d_start is None else abs(d_start)}


# ---------------------------------------------------------------- per-page plain-language readings
def portfolio_plain(rows):
    rows = [r for r in rows if not r.get("suppressed")]
    if not rows:
        return []
    cur, prev = rows[-1], (rows[-2] if len(rows) > 1 else None)
    word, _, d, mom = change_words(cur, prev)
    out = [f"{cur['month'].year} 年 {cur['month'].month} 月底，仍在還款的 {cur['open_accounts']:,} 戶中，{per100(cur['rate30_accounts'])}"
           f"逾期 30 天以上；與上月相比{word}" + (f"（{d:+.2f} 個百分點" + (f"，{ST.fmt_p(mom['p'])}" if mom else "") + "）。" if d is not None else "。")]
    if cur["rate30_balance"] is not None and cur["rate30_accounts"] is not None:
        if cur["rate30_balance"] < cur["rate30_accounts"]:
            out.append(f"以金額計只有 {pct(cur['rate30_balance'])}，低於件數比率：逾期的多是欠款金額較小的帳戶，對總金額的影響比戶數看起來小。")
        else:
            out.append(f"以金額計為 {pct(cur['rate30_balance'])}，不低於件數比率：逾期帳戶的欠款金額不小，金額影響值得注意。")
    out.append(f"更嚴重的逾期 90 天以上：{per100(cur['rate90_accounts'])}。")
    return out


def roll_plain(res):
    m = {r["from"]: r for r in res.get("matrix", []) if not r["suppressed"]}
    out = []

    def share(row, keys):
        return sum((c["pct"] or 0) for c in row["cells"] if c["to"] in keys)
    if "CURRENT" in m:
        r = m["CURRENT"]
        stay = share(r, {"CURRENT"})
        bad = share(r, {"1-29", "30-59", "60-89", "90+", "CHARGED_OFF"})
        out.append(f"上個月正常繳款的帳戶，這個月 {pct(stay, 1)} 仍正常、{pct(bad, 1)} 開始逾期（{per100(bad)}）。")
    if "30-59" in m:
        r = m["30-59"]
        cure = share(r, {"CURRENT"})
        worse = share(r, {"60-89", "90+", "CHARGED_OFF"})
        out.append(f"上個月逾期 30–59 天的帳戶，這個月 {pct(cure, 1)} 已繳回正常、{pct(worse, 1)} 逾期更久或轉銷：前者越高越好，後者越高越危險。")
    if res.get("cure", {}).get("rate") is not None:
        out.append(f"整體來看，所有逾期帳戶中 {pct(res['cure']['rate'], 1)} 在一個月內恢復正常（Cure rate）。")
    if any(r["from"] == "UNKNOWN" for r in res.get("matrix", [])) or any(
            c["to"] == "UNKNOWN" and (c["pct"] or 0) > 0 for r in m.values() for c in r["cells"]):
        out.append("「UNKNOWN」是下個月沒有資料的帳戶，系統不把它當成正常或結清，所以另外一欄。")
    return out


def stress_plain(total, income_shock, rate_shock, dsr_threshold, dbr_threshold):
    if not total or total.get("suppressed"):
        return []
    out = [f"情境假設：每位客戶收入減少 {income_shock}%，浮動利率貸款的利率增加 {int(rate_shock) / 100:.2f} 個百分點（{rate_shock} bps）。"]
    b, s = total.get("dsr_over_share"), total.get("dsr_s_over_share")
    if b is not None and s is not None:
        out.append(f"每月還款超過收入 {_d(dsr_threshold) * 100:.0f}% 的客戶：平常是 {per100(b, '人')}，在這個情境下變成 {per100(s, '人')}"
                   f"（增加 {(_d(s) - _d(b)) * 100:.2f} 個百分點）。")
    b, s = total.get("dbr_over_share"), total.get("dbr_s_over_share")
    if b is not None and s is not None:
        out.append(f"無擔保負債超過月收入 {dbr_threshold} 倍的客戶：平常 {pct(b)}，情境下 {pct(s)}。")
    out.append("這是「如果發生會怎樣」的試算，不是預測，也不代表這些客戶一定會違約。")
    return out


def quality_plain(heat, summary_rows):
    out = []
    worst = None
    for row in heat:
        for c in row["cells"]:
            if c and c.get("rate") is not None and c["denominator"] >= settings.MIN_GROUP_SIZE and (worst is None or c["rate"] > worst[1]["rate"]):
                worst = (row["label"], c)
    if worst:
        lab, c = worst
        out.append(f"最嚴重的缺資料：{lab} {c['month']:%Y-%m}，上個月還在還款的 {c['denominator']:,} 戶中，有 {c['numerator']:,} 戶"
                   f"（{pct(c['rate'])}）這個月沒有資料。")
    inc = next((r for r in summary_rows if r["metric"] == "income_missing_or_zero"), None)
    if inc and inc["rate"] is not None:
        out.append(f"{pct(inc['rate'])} 的客戶沒有收入資料（或收入為 0），他們的負債比會顯示 N/A，不會被當成 0 或高風險。")
    out.append("處理原則：缺資料不等於正常繳款，也不等於已結清；在其他分析頁會另列為「未知」，避免把風險算低。")
    return out
