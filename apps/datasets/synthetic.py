"""Deterministic synthetic consumer-credit portfolio generator (seed=42 default).

FICTIONAL DATA. Behavioural mechanisms (seasonality, prepayment, a deliberately injected
batch deterioration, data-feed gaps) are illustrative and are NOT empirical evidence.
No names, national IDs, phones, addresses or account numbers are generated.
"""
import csv
import math
import random
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .schemas import header

Q2 = Decimal("0.01")
Q6 = Decimal("0.000001")


def month_end(y, m):
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def add_months(d: date, n: int) -> date:
    idx = d.year * 12 + d.month - 1 + n
    return month_end(idx // 12, idx % 12 + 1)


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def amort(p: float, annual: float, n: int) -> float:
    if n <= 0:
        return p
    r = annual / 12
    if r == 0:
        return p / n
    return p * r / (1 - (1 + r) ** (-n))


def d2(x) -> str:
    return str(Decimal(str(max(x, 0))).quantize(Q2, rounding=ROUND_HALF_UP))


def r6(x) -> str:
    return str(Decimal(str(x)).quantize(Q6, rounding=ROUND_HALF_UP))


DPD_BY_K = {0: (0, 0), 1: (1, 29), 2: (30, 59), 3: (60, 89), 4: (90, 119), 5: (120, 149), 6: (150, 179)}
CURE = {1: 0.50, 2: 0.30, 3: 0.18, 4: 0.10, 5: 0.06, 6: 0.04}
STAY = {1: 0.15, 2: 0.15, 3: 0.12, 4: 0.10, 5: 0.10, 6: 0.10}


def generate(out_dir: Path, n_customers=10_000, extra_loans=2_000, seed=42, first=date(2025, 5, 31), n_months=18,
             anomaly=True, feed_gap=True, missing_rate=0.006, dpd_missing_rate=0.002, income_missing_rate=0.035):
    rnd = random.Random(seed)  # nosec B311 - reproducible synthetic data, never used for security
    months = [add_months(first, i) for i in range(n_months)]
    as_of = months[-1]
    out_dir.mkdir(parents=True, exist_ok=True)

    customers = []
    for i in range(1, n_customers + 1):
        inc = max(22_000.0, rnd.lognormvariate(math.log(52_000), 0.45))
        u = rnd.random()
        income = None if u < income_missing_rate else (0.0 if u < income_missing_rate + 0.003 else round(inc, -2))
        customers.append({
            "key": f"SYN-C{i:06d}", "income": income, "risk": rnd.lognormvariate(0, 0.5),
            "ext_debt": rnd.choice([0, 0, 0, rnd.uniform(20_000, 300_000)]),
            "loans": [],
        })

    loans = []
    prod_choices = ["PERSONAL_LOAN"] * 45 + ["CREDIT_CARD"] * 45 + ["MORTGAGE"] * 10

    def new_loan(cust, product):
        li = len(loans) + 1
        if rnd.random() < 0.30:  # pre-window book (left-censored for vintage analysis)
            orig_me = add_months(first, -rnd.randint(1, 28))
        else:
            # moderate book growth; every month (including the as-of month) receives new originations
            orig_me = add_months(first, min(n_months - 1, int(n_months * rnd.random() ** 0.75)))
        orig = date(orig_me.year, orig_me.month, rnd.randint(1, 28))
        inc = cust["income"] or 45_000
        if product == "PERSONAL_LOAN":
            amt = round(min(inc * rnd.uniform(3, 16), 2_000_000), -3)
            term = rnd.choice([36, 48, 60, 84])
            floating = rnd.random() < 0.4
            rate = rnd.uniform(0.028, 0.12)
            coll = None
        elif product == "CREDIT_CARD":
            amt = round(min(inc * rnd.uniform(1, 4), 800_000), -3)  # credit limit
            term, floating, rate, coll = None, False, 0.15, None
        else:
            amt = round(inc * rnd.uniform(40, 110), -4)   # sized so the mortgage payment stays within a plausible DSR
            term = rnd.choice([240, 360])
            floating = rnd.random() < 0.9
            rate = rnd.uniform(0.019, 0.031)
            coll = round(amt / rnd.uniform(0.5, 0.8), -4)
        rate_type = "FLOATING" if floating else "FIXED"
        if rnd.random() < 0.01:
            rate_type = "UNKNOWN"
        ln = {"key": f"SYN-L{li:06d}", "cust": cust, "product": product, "orig": orig, "orig_me": orig_me, "amt": amt,
              "term": term, "rate": rate, "rate_type": rate_type, "coll": coll,
              "anomaly": anomaly and product == "PERSONAL_LOAN" and date(2025, 10, 1) <= orig <= date(2025, 12, 31)}
        loans.append(ln)
        cust["loans"].append(ln)

    for c in customers:
        new_loan(c, rnd.choice(prod_choices))
    for c in rnd.sample(customers, extra_loans):
        have = {lnn["product"] for lnn in c["loans"]}
        new_loan(c, rnd.choice([p for p in ["PERSONAL_LOAN", "CREDIT_CARD", "MORTGAGE"] if p not in have]))

    # affordability: customers with a heavier repayment burden at origination miss payments more often
    for c in customers:
        est = c["ext_debt"] * 0.02
        for ln in c["loans"]:
            est += (ln["amt"] * 0.03 * 0.3) if ln["product"] == "CREDIT_CARD" else amort(ln["amt"], ln["rate"], ln["term"])
        dsr0 = est / (c["income"] or 45_000)
        c["burden"] = min(2.0, max(0.7, 0.6 + 1.2 * dsr0))

    def step(ln, k, m, mob, allow_terminal=True):
        """One month of the delinquency process. Returns (k, state)."""
        c = ln["cust"]
        season = 1.35 if m.month in (2, 3) else (1.10 if m.month in (8, 9) else 1.0)
        p_miss = 0.016 * c["risk"] * c["burden"] * season * {"PERSONAL_LOAN": 1.2, "CREDIT_CARD": 1.0, "MORTGAGE": 0.35}[ln["product"]]
        shocked = ln["anomaly"] and m >= date(2026, 6, 30)
        if shocked:
            p_miss *= 4.0
        if k == 0:
            if rnd.random() < min(p_miss, 0.5):
                k = 1
        else:
            cure = CURE[k] * (0.5 if shocked else 1.0)
            u = rnd.random()
            if u < cure:
                k = 0
            elif u < cure + STAY[k]:
                pass
            else:
                k = min(k + 1, 7 if allow_terminal else 6)
        return k, ("CHARGED_OFF" if k >= 7 else "OPEN")

    # ---------------- simulate monthly snapshots
    snaps = []
    cust_month = {}  # (cust_key, month) -> [balance_unsecured, payment, card_limit, card_balance]
    for ln in loans:
        c = ln["cust"]
        k, state = 0, "OPEN"
        bal = ln["amt"] if ln["product"] != "CREDIT_CARD" else ln["amt"] * rnd.uniform(0.05, 0.6)
        start_mob = 0
        age0 = months_between(ln["orig_me"], first) if ln["orig_me"] < first else 0
        dpd_prev = 0
        if age0 > 0:  # warm-up: run the pre-window months so the window starts from a realistic delinquency mix
            pay = amort(ln["amt"], ln["rate"], ln["term"]) if ln["product"] != "CREDIT_CARD" else 0
            for j in range(1, age0 + 1):
                k, st = step(ln, k, add_months(ln["orig_me"], j), j)
                pp = {"PERSONAL_LOAN": 0.010, "CREDIT_CARD": 0.003, "MORTGAGE": 0.004}[ln["product"]]
                if st != "OPEN" or (k == 0 and rnd.random() < pp):
                    ln["dropped"] = True   # ended before the window: not part of the observed book (like a real current book)
                    break
                if ln["product"] != "CREDIT_CARD" and k == 0:
                    bal = max(bal - (pay - bal * ln["rate"] / 12), 0)
                dpd_prev = 0 if k == 0 else rnd.randint(*DPD_BY_K[k])
            if ln.get("dropped"):
                continue
            start_mob = age0
        mob = start_mob
        terminal_written = False
        for m in months:
            if m < ln["orig_me"]:
                continue
            if terminal_written:
                break
            mob = months_between(ln["orig_me"], m)
            rate_now = ln["rate"]
            rem = None if ln["term"] is None else max(ln["term"] - mob, 0)
            if ln["product"] == "CREDIT_CARD":
                due = max(bal * 0.03, 1000.0) if bal > 0 else 0.0
            else:
                due = amort(bal, rate_now, rem) if rem and bal > 0 else bal
            k_prev = k
            if state == "OPEN" and mob > 0 and not (age0 > 0 and m == first and mob <= start_mob):
                k, state = step(ln, k, m, mob)
                if state == "OPEN" and k == 0:
                    pp = {"PERSONAL_LOAN": 0.010, "CREDIT_CARD": 0.003, "MORTGAGE": 0.004}[ln["product"]]
                    if rnd.random() < pp or (rem is not None and rem == 0):
                        state = "CLOSED"
            if state == "OPEN":
                if k == 0:
                    paid = due
                    if ln["product"] == "CREDIT_CARD":
                        bal = max(min(bal * rnd.uniform(0.85, 1.15) + rnd.uniform(-3000, 6000), ln["amt"] * 1.02), 0)
                    else:
                        bal = max(bal - (due - bal * rate_now / 12), 0)
                else:
                    paid = due * rnd.choice([0, 0, 0.3]) if mob > 0 else due
                lo, hi = DPD_BY_K[k]
                if k == 0:
                    dpd = 0
                elif dpd_prev == 0:
                    dpd = rnd.randint(lo, hi)
                else:   # days past due advance with the calendar instead of being redrawn
                    grow = (m - add_months(m, -1)).days if k > k_prev else 0
                    dpd = min(max(dpd_prev + grow, lo), hi)
                dpd_prev = dpd
            elif state == "CLOSED":
                bal, due, paid, dpd = 0.0, 0.0, bal if bal else 0.0, 0
                terminal_written = True
            else:
                dpd, paid, due = 180 + rnd.randint(0, 20), 0.0, 0.0
                terminal_written = True
            if rnd.random() < dpd_missing_rate:
                dpd_out = ""
            else:
                dpd_out = str(dpd)
            first_row = m == max(ln["orig_me"], first)   # a booked loan always has its first record
            gap = feed_gap and ln["product"] == "MORTGAGE" and m == date(2026, 9, 30)
            missing = not first_row and (rnd.random() < missing_rate or (gap and rnd.random() < 0.07))
            fdd = add_months(ln["orig_me"], 1).replace(day=min(ln["orig"].day, 28)) if ln["product"] != "CREDIT_CARD" else None
            if not missing or terminal_written:
                snaps.append([ln["key"], m.isoformat(), d2(bal), "" if rem is None else str(rem),
                              "" if ln["rate_type"] == "UNKNOWN" else r6(rate_now), d2(due), d2(paid), dpd_out, state,
                              fdd.isoformat() if fdd else "", m.replace(day=10).isoformat()])
            if state == "OPEN" or terminal_written:
                cm = cust_month.setdefault((c["key"], m), [0.0, 0.0, 0.0, 0.0])
                if ln["product"] in ("PERSONAL_LOAN", "CREDIT_CARD") and state == "OPEN":
                    cm[0] += bal
                if state == "OPEN":
                    cm[1] += due
                if ln["product"] == "CREDIT_CARD" and state == "OPEN":
                    cm[2] += ln["amt"]
                    cm[3] += bal

    # ---------------- write CSVs
    def w(kind, rows):
        p = out_dir / f"{kind}.csv"
        with open(p, "w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh, lineterminator="\n")
            wr.writerow(header(kind))
            wr.writerows(rows)
        return p

    cust_rows, csnap_rows = [], []
    for c in customers:
        inc = c["income"]
        last = cust_month.get((c["key"], as_of)) or [0.0, 0.0, 0.0, 0.0]
        cust_rows.append([c["key"], "" if inc is None else d2(inc), "" if inc is None else date(2025, 3, 31).isoformat(),
                          d2(last[0] + c["ext_debt"]), d2(last[1] + c["ext_debt"] * 0.02)])
        for m in months:
            cm = cust_month.get((c["key"], m))
            if cm is None:
                continue
            csnap_rows.append([c["key"], m.isoformat(), "" if inc is None else d2(inc), d2(cm[0] + c["ext_debt"]),
                               d2(cm[1] + c["ext_debt"] * 0.02), d2(cm[2]) if cm[2] else "", d2(cm[3]) if cm[2] else ""])
    loan_rows = [[ln["key"], ln["cust"]["key"], ln["product"], ln["orig"].isoformat(), d2(ln["amt"]),
                  "" if ln["rate_type"] == "UNKNOWN" else r6(ln["rate"]), ln["rate_type"], "" if ln["term"] is None else str(ln["term"]),
                  "" if ln["coll"] is None else d2(ln["coll"]), "" if ln["coll"] is None else ln["orig"].isoformat(), "TWD"]
                 for ln in loans if not ln.get("dropped")]
    return {
        "customers": w("customers", cust_rows),
        "loans": w("loans", loan_rows),
        "monthly_snapshots": w("monthly_snapshots", snaps),
        "customer_monthly_snapshots": w("customer_monthly_snapshots", csnap_rows),
    }
