"""INDEPENDENT reference implementation of the M01-M13 definitions in plain Python over the raw
CSV files (no SQL, no shared code with apps/analytics). Used to cross-check the SQL engine at scale."""
import csv
import math
from collections import defaultdict
from datetime import date
from decimal import Decimal


def _d(v):
    return None if v == "" else Decimal(v)


def _i(v):
    return None if v == "" else int(v)


def _dt(v):
    return None if v == "" else date.fromisoformat(v)


def month_end(y, m):
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def add_months_end(d, n):
    k = d.year * 12 + d.month - 1 + n
    return month_end(k // 12, k % 12 + 1)


def months_diff(a, b):
    return (b.year - a.year) * 12 + b.month - a.month


def minus_months_clamped(d, n):  # same semantics as PostgreSQL date - interval 'n months'
    k = d.year * 12 + d.month - 1 - n
    y, m = k // 12, k % 12 + 1
    return date(y, m, min(d.day, month_end(y, m).day))


class Ref:
    def __init__(self, paths):
        self.customers = {r["customer_key"]: {"inc": _d(r["monthly_verified_income"])} for r in csv.DictReader(open(paths["customers"]))}
        self.loans = {}
        for r in csv.DictReader(open(paths["loans"])):
            self.loans[r["loan_key"]] = {"cust": r["customer_key"], "product": r["product"], "orig": _dt(r["origination_date"]),
                                         "rate_type": r["rate_type"], "coll": _d(r["collateral_value"])}
        self.snaps = defaultdict(dict)  # loan -> month -> row
        for r in csv.DictReader(open(paths["monthly_snapshots"])):
            self.snaps[r["loan_key"]][_dt(r["snapshot_month_end"])] = {
                "bal": _d(r["principal_balance"]), "rem": _i(r["remaining_term_months"]), "rate": _d(r["current_annual_rate"]),
                "dpd": _i(r["dpd"]), "state": r["account_state"], "fdd": _dt(r["first_due_date"])}
        self.csnaps = defaultdict(dict)
        for r in csv.DictReader(open(paths["customer_monthly_snapshots"])):
            self.csnaps[_dt(r["snapshot_month_end"])][r["customer_key"]] = {
                "inc": _d(r["verified_monthly_income"]), "ub": _d(r["unsecured_balance"]), "pay": _d(r["monthly_debt_payment"]),
                "limit": _d(r["card_limit"]), "cbal": _d(r["card_balance"])}
        months = sorted({m for s in self.snaps.values() for m in s})
        self.first, self.as_of = months[0], months[-1]
        self.months = months

    def _prod_ok(self, loan, product):
        return product == "ALL" or self.loans[loan]["product"] == product

    # M01-M03
    def portfolio(self, product, as_of):
        out = []
        for m in [x for x in self.months if x <= as_of]:
            a = defaultdict(lambda: 0)
            a["open_balance"] = a["dpd_known_balance"] = Decimal(0)
            for b in (30, 60, 90):
                a[f"dpd{b}_balance"] = Decimal(0)
            for lk, s in self.snaps.items():
                r = s.get(m)
                if r is None or not self._prod_ok(lk, product):
                    continue
                if r["state"] == "OPEN":
                    a["open_accounts"] += 1
                    a["open_balance"] += r["bal"]
                    if r["dpd"] is None:
                        a["dpd_missing_accounts"] += 1
                    else:
                        a["dpd_known_accounts"] += 1
                        a["dpd_known_balance"] += r["bal"]
                        a["dpd1_accounts"] += r["dpd"] >= 1
                        for b in (30, 60, 90):
                            if r["dpd"] >= b:
                                a[f"dpd{b}_accounts"] += 1
                                a[f"dpd{b}_balance"] += r["bal"]
                elif r["state"] == "CLOSED":
                    a["closed_in_month"] += 1
                else:
                    a["charged_off_in_month"] += 1
            out.append({"month": m, **{k: a[k] for k in ["open_accounts", "open_balance", "dpd_known_accounts", "dpd_known_balance",
                                                         "dpd_missing_accounts", "dpd1_accounts", "dpd30_accounts", "dpd60_accounts", "dpd90_accounts",
                                                         "dpd30_balance", "dpd60_balance", "dpd90_balance", "closed_in_month",
                                                         "charged_off_in_month"]}})
        return out

    # M08
    def vintage(self, product, as_of):
        cells = defaultdict(lambda: defaultdict(int))
        for lk, ln in self.loans.items():
            if not self._prod_ok(lk, product) or ln["orig"] > as_of:
                continue
            cohort = month_end(ln["orig"].year, ln["orig"].month)
            if cohort < self.first:
                continue
            obs = {}
            for m, r in self.snaps.get(lk, {}).items():
                if m <= as_of and not (r["state"] == "OPEN" and r["dpd"] is None):
                    obs[months_diff(ln["orig"], m)] = r
            ct = -1
            while (ct + 1) in obs:
                ct += 1
            term = min((k for k, r in obs.items() if r["state"] != "OPEN"), default=None)
            closed = min((k for k, r in obs.items() if r["state"] == "CLOSED"), default=None)
            ev = min((k for k, r in obs.items() if (r["state"] == "OPEN" and r["dpd"] >= 30) or r["state"] == "CHARGED_OFF"), default=None)
            known = math.inf if (term is not None and term <= ct) or (ev is not None and ev <= ct) else ct
            for k in range(months_diff(cohort, as_of) + 1):
                c = cells[(cohort, k)]
                c["cohort_n"] += 1
                if known >= k:
                    c["cum_known"] += 1
                    c["cum_events"] += ev is not None and ev <= k
                    c["cum_closed"] += closed is not None and closed <= k
                else:
                    c["cum_unknown"] += 1
                r = obs.get(k)
                if r is not None and r["state"] == "OPEN":
                    c["open_known"] += 1
                    c["cur30"] += r["dpd"] >= 30
        return {k: dict(v) for k, v in cells.items()}

    # M09
    @staticmethod
    def bucket(dpd):
        if dpd is None:
            return "UNKNOWN"
        return "CURRENT" if dpd == 0 else "1-29" if dpd < 30 else "30-59" if dpd < 60 else "60-89" if dpd < 90 else "90+"

    def roll(self, obs, product):
        nxt = add_months_end(obs, 1)
        out = defaultdict(int)
        for lk, s in self.snaps.items():
            r = s.get(obs)
            if r is None or r["state"] != "OPEN" or not self._prod_ok(lk, product):
                continue
            n = s.get(nxt)
            to = "UNKNOWN" if n is None else n["state"] if n["state"] != "OPEN" else self.bucket(n["dpd"])
            out[(self.bucket(r["dpd"]), to)] += 1
        return dict(out)

    # M12 raw cells
    def groups(self, dimension, as_of):
        lo = minus_months_clamped(as_of, 6)
        cs = self.csnaps.get(as_of, {})
        out = defaultdict(lambda: [0, 0])
        for lk, s in self.snaps.items():
            r = s.get(as_of)
            if r is None or r["state"] != "OPEN" or r["dpd"] is None:
                continue
            ln = self.loans[lk]
            c = cs.get(ln["cust"])
            inc = c["inc"] if c else None
            pay = c["pay"] if c else None
            mob = months_diff(ln["orig"], as_of)
            if dimension == "product":
                g = ln["product"]
            elif dimension == "cohort_quarter":
                g = f"{ln['orig'].year}-Q{(ln['orig'].month - 1) // 3 + 1}"
            elif dimension == "mob_band":
                g = "1:MOB 0-5" if mob < 6 else "2:MOB 6-11" if mob < 12 else "3:MOB 12-23" if mob < 24 else "4:MOB 24+"
            elif dimension == "income_band":
                g = "0:N/A" if not inc else "1:<30k" if inc < 30000 else "2:30-50k" if inc < 50000 else "3:50-80k" if inc < 80000 else "4:80k+"
            elif dimension == "dsr_band":
                if not inc or pay is None:
                    g = "0:N/A"
                else:
                    x = pay / inc
                    g = "1:<20%" if x < Decimal("0.2") else "2:20-40%" if x < Decimal("0.4") else "3:40-60%" if x < Decimal("0.6") else "4:60%+"
            else:
                prior = [p["dpd"] for m, p in s.items() if lo <= m < as_of and p["dpd"] is not None]
                mx = max(prior) if prior else None
                if mx is not None and mx >= 30:
                    g = "3:30+"                                     # a confirmed 30+ needs no further months
                elif len(prior) < min(6, mob):
                    g = "4:前期資料不完整"                          # a missing month is never a clean month
                else:
                    g = "0:無前期資料" if mx is None else "1:0" if mx == 0 else "2:1-29"
            cell = out[(g, ln["product"])]
            cell[0] += 1
            cell[1] += r["dpd"] >= 30
        return {k: tuple(v) for k, v in out.items()}

    # M13
    def data_quality(self, as_of):
        out = {("income_missing_or_zero", "ALL", None): [sum(1 for c in self.customers.values() if not c["inc"]), len(self.customers)]}
        for lk, s in self.snaps.items():
            p = self.loans[lk]["product"]
            for m, r in s.items():
                if m > as_of or r["state"] != "OPEN":
                    continue
                cell = out.setdefault(("dpd_missing_open_rows", p, None), [0, 0])
                cell[0] += r["dpd"] is None
                cell[1] += 1
                if m < as_of:
                    nm = add_months_end(m, 1)
                    cell = out.setdefault(("missing_month_after_open", p, nm), [0, 0])
                    cell[0] += nm not in s
                    cell[1] += 1
        return {k: tuple(v) for k, v in out.items()}

    # M04/M05/F06
    @staticmethod
    def amort(p, r, n):
        i = r / 12
        return p / n if i == 0 else p * i / (1 - (1 + i) ** (-n))

    @staticmethod
    def pct(vals, q):
        if not vals:
            return None
        v = sorted(vals)
        pos = (len(v) - 1) * q
        lo, hi = math.floor(pos), math.ceil(pos)
        return float(v[lo]) + (float(v[hi]) - float(v[lo])) * (pos - lo)

    def dbr_stress(self, as_of, inc_shock, rate_shock, dbr_t=Decimal(22), dsr_t=Decimal("0.5")):
        delta, missing, simulated = defaultdict(Decimal), defaultdict(int), defaultdict(int)
        for lk, s in self.snaps.items():
            r = s.get(as_of)
            ln = self.loans[lk]
            if r is None or r["state"] != "OPEN" or ln["rate_type"] != "FLOATING":
                continue
            if r["rate"] is None or not r["rem"]:
                missing[ln["cust"]] += 1
                continue
            if r["bal"] <= 0:
                continue
            simulated[ln["cust"]] += 1
            delta[ln["cust"]] += self.amort(r["bal"], r["rate"] + rate_shock, r["rem"]) - self.amort(r["bal"], r["rate"], r["rem"])
        groups = defaultdict(list)
        for ck, c in self.csnaps.get(as_of, {}).items():
            inc = c["inc"]
            band = "N/A" if not inc else "1:<30k" if inc < 30000 else "2:30-50k" if inc < 50000 else "3:50-80k" if inc < 80000 else "4:80k+"
            rec = {"n": 1, "na": not inc, "debt_missing": c["ub"] is None or c["pay"] is None, "ms": missing[ck], "sim": simulated[ck]}
            if inc:
                d_ = delta[ck] if rate_shock > 0 else Decimal(0)
                if c["ub"] is not None:
                    rec.update(dbr=c["ub"] / inc, dbr_s=c["ub"] / (inc * (1 - inc_shock)))
                if c["pay"] is not None:
                    rec.update(dsr=c["pay"] / inc, dsr_s=(c["pay"] + d_) / (inc * (1 - inc_shock)))
            groups[band].append(rec)
            groups["ALL"].append(rec)
        out = {}
        for band, recs in groups.items():
            vals = {k: [r[k] for r in recs if k in r] for k in ("dbr", "dsr", "dbr_s", "dsr_s")}
            out[band] = {"n": len(recs), "na_income": sum(r["na"] for r in recs), "na_debt": sum(r["debt_missing"] for r in recs),
                         "dbr_median": self.pct(vals["dbr"], .5), "dbr_p90": self.pct(vals["dbr"], .9), "dbr_over": sum(x > dbr_t for x in vals["dbr"]),
                         "dsr_median": self.pct(vals["dsr"], .5), "dsr_p90": self.pct(vals["dsr"], .9), "dsr_over": sum(x > dsr_t for x in vals["dsr"]),
                         "dbr_s_median": self.pct(vals["dbr_s"], .5), "dbr_s_p90": self.pct(vals["dbr_s"], .9), "dbr_s_over": sum(x > dbr_t for x in vals["dbr_s"]),
                         "dsr_s_median": self.pct(vals["dsr_s"], .5), "dsr_s_p90": self.pct(vals["dsr_s"], .9), "dsr_s_over": sum(x > dsr_t for x in vals["dsr_s"]),
                         "floating_loans_simulated": sum(r["sim"] for r in recs), "floating_loans_missing_params": sum(r["ms"] for r in recs)}
        return out

    # M11 proxy
    def fpd(self, product, as_of):
        out = defaultdict(lambda: defaultdict(int))
        for lk, ln in self.loans.items():
            if not self._prod_ok(lk, product) or ln["orig"] > as_of:
                continue
            cohort = month_end(ln["orig"].year, ln["orig"].month)
            if cohort < self.first:
                continue
            s = self.snaps.get(lk, {})
            fdds = [r["fdd"] for m, r in s.items() if r["fdd"] is not None and m <= as_of]
            if not fdds:
                continue
            w0 = month_end(min(fdds).year, min(fdds).month)
            w2 = add_months_end(w0, 2)
            obs = {months_diff(w0, m): r for m, r in s.items()
                   if w0 <= m <= w2 and m <= as_of and not (r["state"] == "OPEN" and r["dpd"] is None)}
            ct = -1
            while (ct + 1) in obs:
                ct += 1
            term = min((k for k, r in obs.items() if r["state"] != "OPEN"), default=None)
            ev = min((k for k, r in obs.items() if (r["state"] == "OPEN" and r["dpd"] >= 30) or r["state"] == "CHARGED_OFF"), default=None)
            settled = (term is not None and term <= ct) or (ev is not None and ev <= ct)
            matured = w2 <= as_of
            known = matured and (ct >= 2 or settled)
            c = out[(cohort, ln["product"])]
            c["loans"] += 1
            c["eligible"] += known
            c["events"] += known and ev is not None and ev <= ct
            c["unknown"] += matured and not known
            c["immature"] += not matured
        return {k: dict(v) for k, v in out.items()}
