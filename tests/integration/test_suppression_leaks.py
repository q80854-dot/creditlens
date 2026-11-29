"""Regression tests for suppression leaks found in the analyst/security review (2026-11-29).
Each test checks that a hidden small cell cannot be recovered by subtracting visible numbers."""
from datetime import date
from decimal import Decimal

from apps.analytics import engine as E
from apps.analytics import insights as I
from tests import factories as F


class _Ctx:
    class dataset:
        pk = id = "00000000-0000-0000-0000-000000000000"
        sha256 = "x"
        as_of_date = date(2026, 3, 31)
    months = [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)]


def _fake(monkeypatch, rows_by_template):
    def execute(ctx, name, params):
        rows = rows_by_template[name](params) if callable(rows_by_template[name]) else rows_by_template[name]
        return None, [dict(r) for r in rows], {**params, "as_of": params.get("as_of") or date(2026, 3, 31)}
    monkeypatch.setattr(E, "execute", execute)


def test_segments_hidden_group_is_hidden_in_every_product_view(tmp_path):
    """Counterexample from the review: A=(100,300,200), B=(10,50,200). Before the fix A_g3 = ALL_g3 - B_g3 was derivable."""
    ws = F.workspace()
    customers, loans, snaps, i = [], [], [], 0
    for product, sizes in (("PERSONAL_LOAN", (100, 300, 200)), ("CREDIT_CARD", (10, 50, 200))):
        for g, n in enumerate(sizes):
            for k in range(n):
                i += 1
                customers.append({"customer_key": F.ck(i)})
                loans.append({"loan_key": F.lk(i), "customer_key": F.ck(i), "product": product, "origination_date": f"{2023 + g}-02-10"})
                snaps.append({"loan_key": F.lk(i), "snapshot_month_end": "2026-01-31", "dpd": "40" if k % 7 == 0 else "0"})
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    hidden = {}
    for p in ("PERSONAL_LOAN", "CREDIT_CARD"):
        res, _ = E.segments(F.ctx_for(ds), "cohort_quarter", p)
        hidden[p] = {r["group_key"] for r in res["rows"] if r["suppressed"]}
    assert hidden["PERSONAL_LOAN"] == hidden["CREDIT_CARD"]          # no group visible in one view and hidden in another
    for p in hidden:
        assert len(hidden[p]) != 1                                     # never exactly one hidden cell against a visible total


def test_roll_rate_kpis_exclude_suppressed_rows(monkeypatch):
    rows = [{"from_state": "CURRENT", "to_state": "CURRENT", "accounts": 500}, {"from_state": "CURRENT", "to_state": "1-29", "accounts": 20},
            {"from_state": "30-59", "to_state": "CURRENT", "accounts": 20}, {"from_state": "30-59", "to_state": "60-89", "accounts": 15},
            {"from_state": "90+", "to_state": "CURRENT", "accounts": 3}, {"from_state": "90+", "to_state": "CHARGED_OFF", "accounts": 4}]
    _fake(monkeypatch, {"roll_rate": rows})
    res, _ = E.roll_rate(_Ctx, None, "ALL")
    m90 = next(m for m in res["matrix"] if m["from"] == "90+")
    assert m90["suppressed"] and m90["total"] is None
    assert res["excluded_rows"] == ["90+"]
    assert res["cure"]["cured"] == 20 and res["cure"]["denominator"] == 35       # 90+ row (3 cured) not included
    assert res["deterioration"]["worse"] == 35                                     # 20 + 15, 90+ -> CHARGED_OFF excluded


def test_roll_rate_cure_counts_hidden_when_cure_suppressed(monkeypatch):
    rows = [{"from_state": "CURRENT", "to_state": "CURRENT", "accounts": 500}, {"from_state": "30-59", "to_state": "CURRENT", "accounts": 31}]
    _fake(monkeypatch, {"roll_rate": rows})
    res, _ = E.roll_rate(_Ctx, None, "ALL", min_n=40)
    assert res["cure"]["suppressed"] and res["cure"]["cured"] is None and res["cure"]["denominator"] is None


def test_stress_single_hidden_band_gets_complementary_and_no_raw_counts(monkeypatch):
    def band(name, n, over):
        return {"band": name, "n": n, "na_income": 0, "na_debt": 0, "dbr_over": over, "dsr_over": over, "dbr_s_over": over,
                "dsr_s_over": over, **{k: Decimal("1") for k in ("dbr_median", "dbr_p90", "dsr_median", "dsr_p90", "dbr_s_median",
                                                                  "dbr_s_p90", "dsr_s_median", "dsr_s_p90")}}
    rows = [band("ALL", 240, 30), band("1:0-30k", 100, 10), band("2:30-50k", 60, 15), band("3:50-80k", 60, 4), band("4:80k+", 20, 1)]
    _fake(monkeypatch, {"dbr_stress": rows})
    out, _ = E.dbr_stress(_Ctx)
    hidden = [r["band"] for r in out if r["suppressed"]]
    assert hidden == ["2:30-50k", "4:80k+"] or hidden == ["3:50-80k", "4:80k+"]
    for r in out:
        if r["suppressed"]:
            assert r["dbr_over"] is None and r["dsr_s_over"] is None and r["dbr_over_share"] is None


def test_fpd_total_excludes_suppressed_cohorts(monkeypatch):
    rows = [{"cohort": date(2026, 1, 31), "product": "PERSONAL_LOAN", "loans": 100, "eligible": 100, "events": 5, "unknown": 0, "immature": 0},
            {"cohort": date(2026, 2, 28), "product": "PERSONAL_LOAN", "loans": 12, "eligible": 12, "events": 3, "unknown": 0, "immature": 0}]
    _fake(monkeypatch, {"first_payment_default": rows})
    res, _ = E.first_payment_default(_Ctx)
    assert (res["total"]["eligible"], res["total"]["events"], res["total"]["excluded_cohorts"]) == (100, 5, 1)
    assert res["rows"][1]["events"] is None


def test_portfolio_small_product_hidden_in_every_product_view(monkeypatch):
    sizes = {"PERSONAL_LOAN": 500, "CREDIT_CARD": 400, "MORTGAGE": 12}

    def portfolio_rows(params):
        n = sum(sizes.values()) if params["product"] == "ALL" else sizes[params["product"]]
        return [{"month": date(2026, 3, 31), "open_accounts": n, "open_balance": Decimal(n * 1000), "dpd_known_accounts": n,
                 "dpd_known_balance": Decimal(n * 1000), "dpd_missing_accounts": 0,
                 **{f"dpd{t}_{m}": 1 for t in (30, 60, 90) for m in ("accounts", "balance")}}]
    _fake(monkeypatch, {"portfolio_monthly": portfolio_rows})
    E._SIZE_CACHE.clear()
    for p in sizes:
        rows, _ = E.portfolio(_Ctx, p)
        assert rows[0]["suppressed"] and rows[0]["open_balance"] is None, p     # else ALL - others = MORTGAGE
    rows, _ = E.portfolio(_Ctx, "ALL")
    assert not rows[0]["suppressed"]


def test_vintage_quarter_point_withheld_when_one_month_is_hidden(monkeypatch):
    def cell(c, kn, ev):
        return {"cohort": c, "mob": 0, "cohort_n": kn, "cum_known": kn, "cum_events": ev, "cum_closed": 0, "cum_unknown": 0,
                "open_known": kn, "cur30": ev}
    rows = [cell(date(2026, 1, 31), 100, 5), cell(date(2026, 2, 28), 100, 6), cell(date(2026, 3, 31), 10, 4)]
    _fake(monkeypatch, {"vintage_by_cohort": rows})
    mobs, series, counts = I.vintage_curves(_Ctx)
    assert series[0][1][0] is None                                           # 2026-Q1 M0 would reveal Mar (4 of 10)


def _alert_ctx(tmp_path):
    ws = F.workspace()
    customers = [{"customer_key": F.ck(1)}]
    loans = [{"loan_key": F.lk(1), "customer_key": F.ck(1), "origination_date": "2025-10-10"}]
    months = ["2025-10-31", "2025-11-30", "2025-12-31", "2026-01-31", "2026-02-28", "2026-03-31"]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": m} for m in months]
    return F.ctx_for(F.publish(ws, tmp_path, customers, loans, snaps))


def _run_rules(monkeypatch, ctx, per_month):
    from apps.alerts import rules
    monkeypatch.setattr(rules, "_group_rates", lambda c, m: per_month.get(m, {}))
    monkeypatch.setattr(E, "data_quality", lambda c, as_of=None: ([], {}))
    monkeypatch.setattr(E, "roll_rate", lambda c, t, p: ({"deterioration": {"rate": None, "denominator": None}}, {}))
    from apps.alerts.models import Alert
    with F.in_ws(ctx.dataset.workspace):
        rules.evaluate(ctx, "test")
        return list(Alert.objects.filter(dataset=ctx.dataset).values_list("rule_id", "severity", "observation_month"))


def test_A1_severity_uses_ratio(monkeypatch, tmp_path):
    """1.0% -> 3.5% (+2.5pp, 3.5x): A2 on the same numbers would be HIGH, so A1 must be HIGH too (was MEDIUM)."""
    ctx = _alert_ctx(tmp_path)
    m = ctx.months
    key = ("PERSONAL_LOAN", "ALL")
    per = {m[-2]: {key: (1000, 10)}, m[-1]: {key: (1000, 35)}}
    out = [a for a in _run_rules(monkeypatch, ctx, per) if a[0] == "A1"]
    assert out and out[0][1] == "HIGH"


def test_A2_ignores_small_baseline_months(monkeypatch, tmp_path):
    """Baseline months n=35/0, 70/0, 110/1 (noisy) vs current 150/10: v2 fired HIGH; v3 requires n>=30 per month and pools,
    giving 1/215 = 0.47% -> still fires, but a month with n=20 makes the baseline unreliable and nothing fires."""
    ctx = _alert_ctx(tmp_path)
    m = ctx.months
    key = ("PERSONAL_LOAN", "2025-Q4")
    per = {m[-4]: {key: (20, 0)}, m[-3]: {key: (70, 0)}, m[-2]: {key: (110, 1)}, m[-1]: {key: (150, 10)}}
    assert not [a for a in _run_rules(monkeypatch, ctx, per) if a[0] == "A2" and a[2] == m[-1]]
