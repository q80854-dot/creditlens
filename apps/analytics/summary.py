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


def per100(rate, unit="個帳戶"):
    """0.0254 -> '每 100 個帳戶約有 2.5 個'. Counts are ACCOUNTS (one customer may hold several), never '戶'."""
    if rate is None:
        return "樣本不足，不顯示"
    x = _d(rate) * 100
    if x == 0:
        return f"每 100 {unit}中 0 個"
    if x < Decimal("0.1"):
        return f"每 1,000 {unit}約有 {x * 10:.1f} 個"
    return f"每 100 {unit}約有 {x:.1f} 個"


def pct(rate, digits=2):
    return "N/A" if rate is None else f"{_d(rate) * 100:.{digits}f}%"


def yi(amount):
    return "N/A" if amount is None else f"{_d(amount) / Decimal(100_000_000):,.2f} 億元"


def trend_word(change_pp, higher_is_worse=True):
    """Direction words WITHOUT any significance claim (used only when no test is available)."""
    if change_pp is None:
        return "無法比較", "flat"
    c = _d(change_pp)
    if abs(c) < FLAT_PP:
        return "大致持平", "flat"
    return ("上升" if c > 0 else "下降"), ("bad" if (c > 0) == higher_is_worse else "good")


def _pp(a, b):
    return None if a is None or b is None else (_d(a) - _d(b)) * 100


IN_30 = {"30-59", "60-89", "90+"}


def flows(ctx, prev_month):
    """Paired view of last month -> this month on the SAME accounts (from the roll-rate matrix, ALL products):
    b = accounts that moved INTO 30+, c = accounts that LEFT 30+ (cured, closed, charged off). Exact McNemar test.
    Consecutive months share most accounts, so an independent two-sample test would be invalid here."""
    if prev_month is None:
        return None
    res, _ = E.roll_rate(ctx, prev_month, "ALL")
    cnt = {}
    for p in E.PRODUCTS[1:]:   # sum of the visible single-product matrices (rows with < 30 accounts are excluded)
        rp, _ = E.roll_rate(ctx, prev_month, p)
        for m in rp["matrix"]:
            if m["suppressed"]:
                continue
            for c in m["cells"]:
                cnt[(m["from"], c["to"])] = cnt.get((m["from"], c["to"]), 0) + (c["count"] or 0)
    if not cnt:
        return None
    b = sum(v for (f, t), v in cnt.items() if f in ("CURRENT", "1-29") and t in IN_30)
    c = sum(v for (f, t), v in cnt.items() if f in IN_30 and t in ("CURRENT", "1-29", "CLOSED", "CHARGED_OFF"))
    cured30 = sum(v for (f, t), v in cnt.items() if f in IN_30 and t == "CURRENT")
    known30 = sum(v for (f, t), v in cnt.items() if f in IN_30 and t != "UNKNOWN")
    lo, hi = ST.wilson(cured30, known30) if known30 >= settings.MIN_GROUP_SIZE else (None, None)
    return {"in": b, "out": c, "p": ST.mcnemar_exact(b, c), "cure30": E.ratio(cured30, known30) if known30 >= settings.MIN_GROUP_SIZE else None,
            "cure30_ci": (lo, hi), "cure30_n": known30, "res": res}


def change_words(cur, prev, fl=None):
    """(word, tone, change_pp, flows). Wording follows the paired McNemar test on account flows when available;
    without a valid test only the direction is stated, never '顯著/明顯'."""
    d = _pp(cur["rate30_accounts"], prev["rate30_accounts"] if prev else None)
    if fl is None or d is None:
        w, t = trend_word(d)
    elif fl["p"] >= 0.05:
        w, t = ("略升" if d > 0 else "略降" if d < 0 else "持平") + "，在隨機波動範圍內", "flat"
    elif fl["in"] > fl["out"]:
        w, t = "顯著變差", "bad"
    else:
        w, t = "顯著改善", "good"
    return w, t, d, fl


def month_gap(dq, month):
    """Share of last month's OPEN accounts with no row this month (all products)."""
    num = den = 0
    for r in dq:
        if r["metric"] == "missing_month_after_open" and r["month"] == month and r["denominator"]:
            num += r["numerator"]
            den += r["denominator"]
    return E.ratio(num, den) if den else None


def _quarter_end(label):
    y, q = label.split("-Q")
    m = int(q) * 3
    from datetime import date
    nxt = date(int(y) + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def _months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month


def hot_groups_tested(ctx, as_of, min_mob=6):
    """Origination quarters whose current 30+ rate is higher than the SEASONED peers of the same product.
    - only quarters at least `min_mob` months past their last origination month (young cohorts cannot be 30+ yet);
    - each vs the rest of its product's seasoned quarters (not vs an average that includes itself);
    - Fisher exact when an expected count is < 5, else z-test;
    - Benjamini-Hochberg over ALL product x quarter comparisons together."""
    cands = []
    for p in E.PRODUCTS[1:]:
        seg, _ = E.segments(ctx, "cohort_quarter", p, as_of)
        rows = [g for g in seg["rows"] if not g["suppressed"] and g["n"] and "-Q" in str(g["label"])
                and _months_between(_quarter_end(g["label"]), as_of) >= min_mob]
        for g in rows:
            peers = [x for x in rows if x is not g]
            pn, pe = sum(x["n"] for x in peers), sum(x["events"] for x in peers)
            if pn < settings.MIN_GROUP_SIZE:
                continue
            t = ST.compare_proportions(g["events"], g["n"], pe, pn)
            cands.append({"product": p, "label": E.PRODUCT_LABELS[p], "group": g["label"], "rate": g["rate"], "n": g["n"],
                          "events": g["events"], "base": E.ratio(pe, pn), "p": t["p"], "method": t["method"], "ci": t["ci"],
                          "rel": (g["rate"] / E.ratio(pe, pn)) if pe else None, "pp": (g["rate"] - E.ratio(pe, pn)) * 100})
    for c, q in zip(cands, ST.benjamini_hochberg([c["p"] for c in cands]), strict=True):
        c["q"] = q
    hot = [c for c in cands if c["q"] < 0.05 and c["pp"] > 0]
    hot.sort(key=lambda c: c["pp"], reverse=True)
    return hot, len(cands)


def mix_sentence(cur, by_prod):
    """Explain why the balance-weighted rate differs from the count rate: product mix vs within-product size effect."""
    if cur["rate30_balance"] is None or cur["rate30_accounts"] is None:
        return None
    gap = abs(_d(cur["rate30_balance"]) - _d(cur["rate30_accounts"]))
    within = [abs(_d(r["rate30_balance"]) - _d(r["rate30_accounts"])) for r in by_prod
              if not r.get("suppressed") and r["rate30_balance"] is not None and r["rate30_accounts"] is not None]
    if within and gap > 0 and max(within) < gap / 2:
        return (f"以金額計 {pct(cur['rate30_balance'])}、以件數計 {pct(cur['rate30_accounts'])}。各產品內兩者接近，差異主要來自"
                "產品組合（金額大的房貸逾期率低），不代表逾期帳戶的欠款金額比較小。")
    if cur["rate30_balance"] < cur["rate30_accounts"]:
        return f"以金額計 {pct(cur['rate30_balance'])}，低於件數比率 {pct(cur['rate30_accounts'])}：同產品內逾期帳戶的欠款金額也偏小。"
    return f"以金額計 {pct(cur['rate30_balance'])}，不低於件數比率 {pct(cur['rate30_accounts'])}：逾期帳戶的欠款金額不小，金額影響值得注意。"


def build(ctx, as_of=None):
    rows, params = E.portfolio(ctx, "ALL", as_of)
    rows = [r for r in rows if not r.get("suppressed")]
    if not rows:
        return {"empty": True, "params": params}
    cur = rows[-1]
    prev = rows[-2] if len(rows) >= 2 else None
    year_ago = rows[-13] if len(rows) >= 13 else rows[0]
    d_start = _pp(cur["rate30_accounts"], year_ago["rate30_accounts"])

    dq, _ = E.data_quality(ctx, params["as_of"])
    gap_cur = month_gap(dq, cur["month"])
    gap_prev = month_gap(dq, prev["month"]) if prev else None
    bal_chg, bal_note = None, None
    if prev and prev["open_balance"]:
        if max(gap_cur or 0, gap_prev or 0) > Decimal("0.01"):
            m = prev["month"] if (gap_prev or 0) >= (gap_cur or 0) else cur["month"]
            bal_note = f"（{m:%Y-%m} 有 {pct(max(gap_cur or 0, gap_prev or 0))} 的帳戶缺資料，月變動會失真，因此不比較）"
        else:
            bal_chg = (_d(cur["open_balance"]) - _d(prev["open_balance"])) / _d(prev["open_balance"]) * 100

    fl = flows(ctx, prev["month"]) if prev else None
    word_prev, tone_prev, d_prev, _ = change_words(cur, prev, fl)

    # ---- statistical qualification (sampling/process variation only, never causes)
    tests = []
    if fl:
        sig = fl["p"] < 0.05
        tests.append({"q": "本月逾期增加是真的，還是隨機波動？", "method": "McNemar 配對檢定（同一批帳戶上月→本月的進出）",
                      "result": f"進入逾期 30+：{fl['in']:,} 個帳戶；離開（恢復、結清或轉銷）：{fl['out']:,} 個；{ST.fmt_p(fl['p'])}",
                      "verdict": ("顯著增加" if fl["in"] > fl["out"] else "顯著減少") if sig else "在隨機波動範圍內",
                      "meaning": ("兩個月大多是同一批帳戶，所以比較「誰進來、誰出去」。進入明顯多於離開，逾期增加不是偶然。" if sig and fl["in"] > fl["out"]
                                  else "離開明顯多於進入，逾期減少不是偶然。" if sig else "進入與離開的差距在隨機波動範圍內，不宜過度解讀。"),
                      "sig": sig})
    mk = ST.mann_kendall_hr([r["rate30_accounts"] for r in rows[-12:]])
    if mk:
        sig = mk["p"] < 0.05
        tests.append({"q": f"近 {mk['n']} 個月是否有持續的趨勢？", "method": "Mann-Kendall 趨勢檢定（已校正相鄰月份的自我相關）＋Sen 中位數斜率",
                      "result": f"方向：{mk['direction']}；中位數斜率每月 {mk['sen_slope'] * 100:+.3f} 個百分點；{ST.fmt_p(mk['p'])}",
                      "verdict": f"顯著{mk['direction']}" if sig else "無顯著趨勢",
                      "meaning": ("即使考慮相鄰月份彼此相關，趨勢仍在統計上成立。" if sig else "看不出穩定的方向。"), "sig": sig})
    base_win = slice(max(0, len(rows) - 13), len(rows) - 1)   # Phase-I baseline: the 12 months BEFORE the month judged
    pc = ST.p_chart([r["dpd30_accounts"] for r in rows], [r["dpd_known_accounts"] for r in rows], baseline=base_win)
    if pc:
        last_i = len(rows) - 1
        sigs = [k for i, k in pc["signals"] if i == last_i]
        names = {"above": "超出管制上限（3σ）", "below": "低於管制下限（3σ）", "run_above": "連續 8 個月高於平均",
                 "run_below": "連續 8 個月低於平均", "trend_up": "連續 6 個月上升"}
        lp = pc["points"][last_i]
        tests.append({"q": "最新月份是否超出過去 12 個月的「正常波動範圍」？", "method": "p 管制圖（基準＝前 12 個月，不含本月；界限＝平均 ± 3 標準差）",
                      "result": f"本月 {pct(lp['p'])}；前 12 個月平均 {pct(pc['centre'])}；管制界限 {pct(lp['lcl'])} ～ {pct(lp['ucl'])}",
                      "verdict": "、".join(names[k] for k in sigs) if sigs else "在正常波動範圍內",
                      "meaning": ("超出依過去 12 個月算出的正常範圍，值得追查。" if sigs else "仍在過去 12 個月的正常波動範圍內。"), "sig": bool(sigs)})

    by_prod, _ = E.dpd_by_product(ctx, params["as_of"])
    prods = sorted([r for r in by_prod if not r.get("suppressed") and r["rate30_accounts"] is not None],
                   key=lambda r: r["rate30_accounts"], reverse=True)
    hot_groups, n_tested = hot_groups_tested(ctx, params["as_of"])

    roll = fl["res"] if fl else {"cure": {}, "deterioration": {}}
    worse = roll["deterioration"].get("rate")
    cure30 = fl["cure30"] if fl else None

    recent = {r["month"] for r in rows[-3:]}
    gaps = sorted([r for r in dq if r["metric"] == "missing_month_after_open" and r["month"] in recent and r["rate"] is not None
                   and (r["denominator"] or 0) >= settings.MIN_GROUP_SIZE], key=lambda r: r["rate"], reverse=True)
    worst_gap = gaps[0] if gaps else None
    income = next((r for r in dq if r["metric"] == "income_missing_or_zero"), None)

    headline = [
        f"截至 {cur['month'].year} 年 {cur['month'].month} 月底，在外餘額（還款中帳戶本金）{yi(cur['open_balance'])}，共 {cur['open_accounts']:,} 個帳戶"
        + (f"，比上月{'增加' if bal_chg >= 0 else '減少'} {abs(bal_chg):.1f}%" if bal_chg is not None else (bal_note or "")) + "。",
        f"逾期 30 天以上：{per100(cur['rate30_accounts'])}（{pct(cur['rate30_accounts'])}），與上月相比{word_prev}"
        + (f"（{d_prev:+.2f} 個百分點）" if d_prev is not None else "") + "。",
    ]
    if mk and mk["p"] < 0.05:
        headline.append(f"近 {mk['n']} 個月有統計上顯著的{mk['direction']}趨勢，中位數每月約 {abs(mk['sen_slope']) * 100:.2f} 個百分點。")
    if hot_groups:
        g = hot_groups[0]
        headline.append(f"問題最集中在「{g['label']} {g['group']} 撥款」：{per100(g['rate'])}逾期 30 天以上，"
                        f"是同產品其他已熟成批次（{pct(g['base'])}）的 {g['rel']:.1f} 倍，經統計檢定與多重比較校正後仍顯著。")
    elif prods:
        headline.append(f"逾期比率最高的產品是{E.PRODUCT_LABELS[prods[0]['product']]}（{pct(prods[0]['rate30_accounts'])}）；"
                        "沒有任何已熟成的撥款批次在校正後顯著高於同產品其他批次。")
    if worst_gap and worst_gap["rate"] > Decimal("0.05"):
        headline.append(f"資料提醒：{E.PRODUCT_LABELS.get(worst_gap['product'], worst_gap['product'])} {worst_gap['month']:%Y-%m} "
                        f"有 {pct(worst_gap['rate'])} 的帳戶當月沒有資料。這些帳戶不計入當月數字（不當成正常繳款），"
                        "在遷移分析中另列「未知」；相關數字請保守解讀。")

    cards = [
        {"q": "規模有多大？", "a": yi(cur["open_balance"]), "sub": f"{cur['open_accounts']:,} 個帳戶仍在還款中",
         "explain": "尚未結清、未轉銷帳戶的本金餘額（含信用卡應收帳款）加總。"
                    + (f"比上月{'增加' if bal_chg >= 0 else '減少'} {abs(bal_chg):.1f}%。" if bal_chg is not None else (bal_note or "")),
         "link": "/portfolio"},
        {"q": "逾期有多嚴重？", "a": per100(cur["rate30_accounts"]), "sub": f"逾期 30 天以上占 {pct(cur['rate30_accounts'])}",
         "explain": f"與上月相比{word_prev}" + (f"（{d_prev:+.2f} 個百分點）。" if d_prev is not None else "。")
         + (f"同一批帳戶中，本月新進入逾期 {fl['in']:,} 個、離開 {fl['out']:,} 個。" if fl else ""),
         "tone": tone_prev, "word": word_prev, "link": "/portfolio"},
        {"q": "問題集中在哪裡？",
         "a": f"{hot_groups[0]['label']} {hot_groups[0]['group']}" if hot_groups else (E.PRODUCT_LABELS[prods[0]['product']] if prods else "—"),
         "sub": (f"{per100(hot_groups[0]['rate'])}，為同產品其他批次 {hot_groups[0]['rel']:.1f} 倍" if hot_groups
                 else "沒有顯著異常的已熟成批次"),
         "explain": f"比較 {n_tested} 個已熟成（撥款滿 6 個月）的「產品 × 撥款季」；只列出經多重比較校正後仍顯著高於同產品其他批次者。",
         "link": (f"/analytics/vintage?product={hot_groups[0]['product']}" if hot_groups else "/analytics/segments")},
        {"q": "數字可以相信嗎？",
         "a": "大致可信" if not worst_gap or worst_gap["rate"] <= Decimal("0.05") else "需保守解讀",
         "sub": (f"最近 3 個月最高缺漏 {pct(worst_gap['rate'])}" if worst_gap else "最近 3 個月無明顯缺漏"),
         "explain": "缺資料的帳戶不會被當成「正常繳款」。"
                    + (f"收入缺漏或為 0 的客戶占 {pct(income['rate'])}，這些客戶不計算負債比。" if income and income["rate"] is not None else ""),
         "tone": "flat" if not worst_gap or worst_gap["rate"] <= Decimal("0.05") else "bad", "link": "/analytics/quality"},
    ]

    table = [
        {"item": "逾期 30 天以上（件數比率，月底時點值）", "now": pct(cur["rate30_accounts"]), "vs": f"上月 {pct(prev['rate30_accounts']) if prev else 'N/A'}",
         "meaning": f"{per100(cur['rate30_accounts'])}已逾期一個月以上；{word_prev}。", "link": "/portfolio"},
        {"item": "逾期 90 天以上（較嚴重）", "now": pct(cur["rate90_accounts"]), "vs": f"上月 {pct(prev['rate90_accounts']) if prev else 'N/A'}",
         "meaning": f"{per100(cur['rate90_accounts'])}已逾期三個月以上，收回難度較高。", "link": "/portfolio"},
        {"item": "逾期金額占比（以金額計）", "now": pct(cur["rate30_balance"]), "vs": f"件數比率 {pct(cur['rate30_accounts'])}",
         "meaning": mix_sentence(cur, by_prod) or "N/A", "link": "/portfolio?measure=balance"},
        {"item": "狀態比上月變差的帳戶", "now": pct(worse) if worse is not None else "N/A",
         "vs": "上月與本月狀態都已知的帳戶", "meaning": f"{per100(worse)}比上月更差（正常→逾期，或逾期天數加深、轉銷）。" if worse is not None else "樣本不足。",
         "link": "/analytics/roll-rate"},
        {"item": "逾期 30 天以上的恢復率", "now": pct(cure30) if cure30 is not None else "N/A",
         "vs": "上月逾期 30 天以上、本月狀態已知的帳戶",
         "meaning": f"上月逾期 30 天以上的帳戶中，{per100(cure30, '個逾期帳戶')}本月已繳回正常；越高越好。" if cure30 is not None else "樣本不足。",
         "link": "/analytics/roll-rate"},
    ]
    for g in hot_groups[:3]:
        table.append({"item": f"{g['label']} {g['group']} 撥款批次（目前逾期 30+，時點值）", "now": pct(g["rate"]),
                      "vs": f"同產品其他已熟成批次 {pct(g['base'])}",
                      "meaning": (f"高出 {g['pp']:.2f} 個百分點（{g['rel']:.1f} 倍），{g['n']:,} 個帳戶；{g['method']}，"
                                  f"校正後 q {ST.fmt_p(g['q'])[2:]}；描述現象，不代表原因。"),
                      "link": f"/analytics/vintage?product={g['product']}"})

    return {"empty": False, "params": params, "as_of": cur["month"], "headline": headline, "cards": cards, "table": table,
            "hot_groups": hot_groups[:5], "products": prods, "rows": rows, "d_prev": d_prev, "d_start": d_start,
            "year_ago": year_ago, "worst_gap": worst_gap, "tests": tests, "pchart": pc, "flows": fl, "n_tested": n_tested,
            "d_start_abs": None if d_start is None else abs(d_start)}


# ---------------------------------------------------------------- per-page plain-language readings
def portfolio_plain(rows, fl=None, by_prod=None):
    rows = [r for r in rows if not r.get("suppressed")]
    if not rows:
        return []
    cur, prev = rows[-1], (rows[-2] if len(rows) > 1 else None)
    word, _, d, _ = change_words(cur, prev, fl)
    out = [f"{cur['month'].year} 年 {cur['month'].month} 月底，仍在還款的 {cur['open_accounts']:,} 個帳戶中，{per100(cur['rate30_accounts'])}"
           f"逾期 30 天以上；與上月相比{word}" + (f"（{d:+.2f} 個百分點）。" if d is not None else "。")]
    if fl:
        out.append(f"同一批帳戶中，本月新進入逾期 30+ 的有 {fl['in']:,} 個、離開的有 {fl['out']:,} 個（McNemar 配對檢定 {ST.fmt_p(fl['p'])}）。")
    ms = mix_sentence(cur, by_prod or [])
    if ms:
        out.append(ms)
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
        out.append(f"整體來看，上月逾期（含 1–29 天）的帳戶中 {pct(res['cure']['rate'], 1)} 本月已恢復正常（Cure rate）。")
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
        out.append(f"最嚴重的缺資料：{lab} {c['month']:%Y-%m}，上個月還在還款的 {c['denominator']:,} 個帳戶中，有 {c['numerator']:,} 個"
                   f"（{pct(c['rate'])}）這個月沒有資料。")
    inc = next((r for r in summary_rows if r["metric"] == "income_missing_or_zero"), None)
    if inc and inc["rate"] is not None:
        out.append(f"{pct(inc['rate'])} 的客戶沒有收入資料（或收入為 0），他們的負債比會顯示 N/A，不會被當成 0 或高風險。")
    out.append("處理原則：缺資料不等於正常繳款，也不等於已結清；在其他分析頁會另列為「未知」，避免把風險算低。")
    return out
