#!/usr/bin/env python
"""P1 offline research — month-to-month delinquency transitions on REAL public data
(UCI Default of Credit Card Clients, Taiwan, Apr–Sep 2005; CC BY 4.0). Aggregate output only.

Repayment status PAY_x (per data documentation): -1 = paid duly, 1..9 = payment delay of N months; the
undocumented values -2 and 0 are commonly read as "no consumption" / "revolving, minimum paid" — both treated as
not delayed here (stated as an assumption). Buckets: 正常(<=0), 延遲1個月, 延遲2個月, 延遲3個月以上.
Run: .venv-research/bin/python -I research/uci_default/roll.py data/raw/uci/uci_350.zip
"""
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ROOT, load  # noqa: E402  (same checksum-verified, in-memory loader)

MONTHS = [("PAY_6", "2005-04"), ("PAY_5", "2005-05"), ("PAY_4", "2005-06"), ("PAY_3", "2005-07"), ("PAY_2", "2005-08"), ("PAY_1", "2005-09")]
BUCKETS = ["正常", "延遲1個月", "延遲2個月", "延遲3個月以上"]
MIN_N = 30


def bucket(v):
    v = int(v)
    return "正常" if v <= 0 else "延遲1個月" if v == 1 else "延遲2個月" if v == 2 else "延遲3個月以上"


def main(zip_path):
    df, digest = load(Path(zip_path))
    df = df.rename(columns={"PAY_0": "PAY_1"}) if "PAY_0" in df.columns else df
    trans, monthly, impossible, per_step = Counter(), [], 0, []
    for (c0, m0), (c1, m1) in zip(MONTHS, MONTHS[1:], strict=False):
        a, b = df[c0].astype(int), df[c1].astype(int)
        step = Counter()
        for x, y in zip(a, b, strict=True):
            step[(bucket(x), bucket(y))] += 1
            if y > 0 and y > max(x, 0) + 1:   # delay cannot grow by more than one month in one month
                impossible += 1
        trans.update(step)
        cur = sum(v for (f, _), v in step.items() if f == "正常")
        cur_bad = sum(v for (f, t), v in step.items() if f == "正常" and t != "正常")
        delq = sum(v for (f, _), v in step.items() if f != "正常")
        cured = sum(v for (f, t), v in step.items() if f != "正常" and t == "正常")
        per_step.append({"from": m0, "to": m1, "current_n": cur, "current_to_delinquent": round(cur_bad / cur, 4) if cur else None,
                         "delinquent_n": delq, "cure_rate": round(cured / delq, 4) if delq >= MIN_N else None})
    for c, m in MONTHS:
        s = df[c].astype(int)
        monthly.append({"month": m, "n": int(len(s)), "delayed_share": round(float((s > 0).mean()), 4),
                        "delayed_2plus_share": round(float((s >= 2).mean()), 4)})
    matrix = []
    for f in BUCKETS:
        tot = sum(trans[(f, t)] for t in BUCKETS)
        matrix.append({"from": f, "n": tot, "suppressed": tot < MIN_N,
                       "cells": [{"to": t, "count": trans[(f, t)], "pct": round(trans[(f, t)] / tot, 4) if tot >= MIN_N else None}
                                 for t in BUCKETS]})
    total_pairs = sum(trans.values())
    res = {"dataset": {"name": "UCI Default of Credit Card Clients (id 350)", "license": "CC BY 4.0", "sha256_zip": digest,
                       "period": "2005-04 → 2005-09（6 個月、5 次遷移）", "accounts": int(len(df))},
           "assumptions": ["PAY 值 -2、-1、0 視為「未延遲」（資料文件未完整定義 -2 與 0）", "延遲 N 個月 ≈ 逾期 30×N 天以上（月資料無法精確換算 DPD）",
                           "5 次月遷移合併計算；每列最小樣本 30"],
           "pooled_matrix": matrix, "buckets": BUCKETS, "per_step": per_step, "monthly_delay_share": monthly,
           "data_quality": {"transition_pairs": total_pairs, "impossible_jumps": impossible,
                            "impossible_share": round(impossible / total_pairs, 4),
                            "note": "延遲月數在一個月內增加超過 1，邏輯上不可能；顯示原始資料的編碼不一致，結果應審慎解讀"},
           "limitations": ["2005 年台灣信用卡歷史資料，不代表任何現行銀行組合", "僅 6 個月，無法做 Vintage／帳齡分析", "描述性統計，非因果"],
           "executed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    out = ROOT / "research" / "results" / "uci_roll.json"
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps({"pairs": total_pairs, "impossible": impossible, "per_step": per_step}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data/raw/uci/uci_350.zip"))
