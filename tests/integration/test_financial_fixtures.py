"""Financial validation on independent hand-built fixtures, executed through the real import
pipeline + approved SQL templates + RLS (spec §10). Expected values are written by hand."""
from decimal import Decimal

import pytest

from apps.analytics import engine as E
from apps.core.errors import AppError
from tests import factories as F

pytestmark = pytest.mark.fin
M = "2026-01-31"


def _dpd_fixture(ws, tmp_path):
    customers = [{"customer_key": F.ck(i)} for i in range(1, 7)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i)} for i in range(1, 7)]
    snaps = [{"loan_key": F.lk(i), "snapshot_month_end": M, "dpd": str(d), "principal_balance": f"{b}.00"}
             for i, d, b in [(1, 0, 100), (2, 30, 200), (3, 60, 300), (4, 90, 400)]]
    snaps.append({"loan_key": F.lk(5), "snapshot_month_end": M, "dpd": "0", "account_state": "CLOSED", "principal_balance": "0.00"})
    snaps.append({"loan_key": F.lk(6), "snapshot_month_end": M, "dpd": "", "principal_balance": "1000.00"})  # dpd missing
    return F.publish(ws, tmp_path, customers, loans, snaps)


def test_M01_M02_M03_dpd_rates_hand_calculated(tmp_path):
    ws = F.workspace()
    ds = _dpd_fixture(ws, tmp_path)
    rows, _ = E.portfolio(F.ctx_for(ds), min_n=1)
    r = rows[0]
    assert r["open_accounts"] == 5                      # CLOSED excluded
    assert r["open_balance"] == Decimal("2000.00")      # M01: 100+200+300+400+1000 (OPEN only)
    assert r["dpd_known_accounts"] == 4 and r["dpd_missing_accounts"] == 1
    assert r["rate30_accounts"] == Decimal("0.75")      # 3/4
    assert r["rate30_balance"] == Decimal("0.9")        # 900/1000
    assert r["rate90_accounts"] == Decimal("0.25")      # 1/4
    assert r["rate90_balance"] == Decimal("0.4")        # 400/1000
    by_prod, _ = E.dpd_by_product(F.ctx_for(ds), min_n=1)
    assert [p["product"] for p in by_prod] == ["PERSONAL_LOAN"]


def test_zero_denominator_is_na_not_zero(tmp_path):
    ws = F.workspace()
    ds = F.publish(ws, tmp_path, [{"customer_key": F.ck(1)}], [{"loan_key": F.lk(1), "customer_key": F.ck(1)}],
                   [{"loan_key": F.lk(1), "snapshot_month_end": M, "dpd": ""}])
    r = E.portfolio(F.ctx_for(ds), min_n=1)[0][0]
    assert r["dpd_known_accounts"] == 0
    assert r["rate30_accounts"] is None and r["rate90_balance"] is None


def test_M04_M05_F06_dbr_dsr_stress_no_double_count(tmp_path):
    ws = F.workspace()
    customers = [{"customer_key": F.ck(1)}, {"customer_key": F.ck(2), "monthly_verified_income": ""},
                 {"customer_key": F.ck(3), "monthly_verified_income": "0.00"}]
    loans = [{"loan_key": F.lk(1), "customer_key": F.ck(1)}, {"loan_key": F.lk(2), "customer_key": F.ck(1), "product": "CREDIT_CARD"},
             {"loan_key": F.lk(3), "customer_key": F.ck(2)}, {"loan_key": F.lk(4), "customer_key": F.ck(3)}]
    snaps = [{"loan_key": F.lk(i), "snapshot_month_end": M} for i in range(1, 5)]
    csnaps = [{"customer_key": F.ck(1), "snapshot_month_end": M, "verified_monthly_income": "50000.00", "unsecured_balance": "600000.00",
               "monthly_debt_payment": "15000.00"},
              {"customer_key": F.ck(2), "snapshot_month_end": M, "verified_monthly_income": "", "unsecured_balance": "100.00", "monthly_debt_payment": "10.00"},
              {"customer_key": F.ck(3), "snapshot_month_end": M, "verified_monthly_income": "0.00", "unsecured_balance": "100.00", "monthly_debt_payment": "10.00"}]
    ds = F.publish(ws, tmp_path, customers, loans, snaps, csnaps)
    rows, _ = E.dbr_stress(F.ctx_for(ds), "0", "0", min_n=1)
    allrow = next(r for r in rows if r["band"] == "ALL")
    assert allrow["n"] == 3 and allrow["na_income"] == 2          # missing and zero income are N/A, not 0/inf
    assert Decimal(str(allrow["dbr_median"])) == Decimal("12")     # 600,000 / 50,000 (two loans did not double count)
    assert Decimal(str(allrow["dsr_median"])) == Decimal("0.3")
    rows, _ = E.dbr_stress(F.ctx_for(ds), "20", "0", min_n=1)
    allrow = next(r for r in rows if r["band"] == "ALL")
    assert Decimal(str(allrow["dbr_s_median"])) == Decimal("15")
    assert Decimal(str(allrow["dsr_s_median"])) == Decimal("0.375")


def test_rate_shock_sql_matches_python_decimal_and_skips_missing_params(tmp_path):
    from apps.analytics.finance import amortized_payment
    ws = F.workspace()
    customers = [{"customer_key": F.ck(1)}]
    loans = [{"loan_key": F.lk(1), "customer_key": F.ck(1), "rate_type": "FLOATING", "annual_rate": "0.06"},
             {"loan_key": F.lk(2), "customer_key": F.ck(1), "rate_type": "FLOATING", "annual_rate": ""},
             {"loan_key": F.lk(3), "customer_key": F.ck(1), "rate_type": "FIXED"}]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": M, "principal_balance": "120000.00", "remaining_term_months": "12", "current_annual_rate": "0.06"},
             {"loan_key": F.lk(2), "snapshot_month_end": M, "principal_balance": "50000.00", "remaining_term_months": "12", "current_annual_rate": ""},
             {"loan_key": F.lk(3), "snapshot_month_end": M, "principal_balance": "50000.00", "remaining_term_months": "12", "current_annual_rate": "0.06"}]
    csnaps = [{"customer_key": F.ck(1), "snapshot_month_end": M, "verified_monthly_income": "50000.00", "monthly_debt_payment": "15000.00"}]
    ds = F.publish(ws, tmp_path, customers, loans, snaps, csnaps)
    rows, _ = E.dbr_stress(F.ctx_for(ds), "0", "100", min_n=1)
    r = next(x for x in rows if x["band"] == "ALL")
    delta = amortized_payment(Decimal("120000"), Decimal("0.07"), 12) - amortized_payment(Decimal("120000"), Decimal("0.06"), 12)
    expected = (Decimal("15000") + delta) / Decimal("50000")
    assert abs(Decimal(str(r["dsr_s_median"])) - expected) < Decimal("0.0000001")
    assert r["floating_loans_simulated"] == 1 and r["floating_loans_missing_params"] == 1  # fixed loan not repriced


def _roll_fixture(ws, tmp_path, extra=None):
    n = 3 + len(extra or [])
    customers = [{"customer_key": F.ck(i)} for i in range(1, n + 1)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i)} for i in range(1, n + 1)]
    t, t1 = "2026-01-31", "2026-02-28"
    snaps = [{"loan_key": F.lk(i), "snapshot_month_end": t, "dpd": "0"} for i in range(1, 4)]
    snaps += [{"loan_key": F.lk(1), "snapshot_month_end": t1, "dpd": "0"}, {"loan_key": F.lk(2), "snapshot_month_end": t1, "dpd": "35"}]
    # loan 3 has no t+1 row -> UNKNOWN; anchor month t+1 exists via loans 1,2
    snaps += extra or []
    return F.publish(ws, tmp_path, customers, loans, snaps)


def test_M09_roll_rate_one_third_each_and_unknown(tmp_path):
    ws = F.workspace()
    ds = _roll_fixture(ws, tmp_path)
    res, _ = E.roll_rate(F.ctx_for(ds), "2026-01-31", min_n=1)
    row = next(m for m in res["matrix"] if m["from"] == "CURRENT")
    cells = {c["to"]: c for c in row["cells"]}
    third = Decimal(1) / Decimal(3)
    assert row["total"] == 3
    assert cells["CURRENT"]["pct"] == third and cells["30-59"]["pct"] == third and cells["UNKNOWN"]["pct"] == third
    assert cells["CLOSED"]["count"] == 0                             # missing next month is NOT treated as closed
    assert abs(row["row_sum"] - 1) < Decimal("1e-20")


def test_M09_terminal_destinations_and_M10_cure(tmp_path):
    ws = F.workspace()
    extra = [{"loan_key": F.lk(4), "snapshot_month_end": "2026-01-31", "dpd": "45"},
             {"loan_key": F.lk(4), "snapshot_month_end": "2026-02-28", "dpd": "0"},              # cured
             {"loan_key": F.lk(5), "snapshot_month_end": "2026-01-31", "dpd": "65"},
             {"loan_key": F.lk(5), "snapshot_month_end": "2026-02-28", "dpd": "190", "account_state": "CHARGED_OFF"},
             {"loan_key": F.lk(6), "snapshot_month_end": "2026-01-31", "dpd": "10"},
             {"loan_key": F.lk(6), "snapshot_month_end": "2026-02-28", "dpd": "0", "account_state": "CLOSED", "principal_balance": "0.00"},
             {"loan_key": F.lk(7), "snapshot_month_end": "2026-01-31", "dpd": "20"}]              # no t+1 -> unknown
    ds = _roll_fixture(ws, tmp_path, extra)
    res, _ = E.roll_rate(F.ctx_for(ds), "2026-01-31", min_n=1)
    m = {r["from"]: {c["to"]: c["count"] for c in r["cells"]} for r in res["matrix"]}
    assert m["60-89"]["CHARGED_OFF"] == 1 and m["1-29"]["CLOSED"] == 1 and m["1-29"]["UNKNOWN"] == 1
    # cure: delinquent at t = loans 4,5,6,7; known next = 4,5,6 -> cured 1 / 3; unknown disclosed separately
    assert res["cure"]["cured"] == 1 and res["cure"]["denominator"] == 3 and res["cure"]["unknown"] == 1
    assert res["cure"]["rate"] == Decimal(1) / Decimal(3)


def test_roll_rate_without_forward_window_is_rejected(tmp_path):
    ws = F.workspace()
    ds = _roll_fixture(ws, tmp_path)
    with pytest.raises(AppError) as e:
        E.roll_rate(F.ctx_for(ds), "2026-02-28", min_n=1)
    assert e.value.code == "NO_FORWARD_WINDOW"


def _vintage_fixture(ws, tmp_path, gap_loan=False):
    customers = [{"customer_key": F.ck(i)} for i in range(1, 6)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2026-01-10"} for i in range(1, 6)]
    months = ["2026-01-31", "2026-02-28", "2026-03-31"]
    dpd = {1: [0, 30, 0], 2: [0, 0, 35], 3: [0, 0, 0], 4: [0, 0, 0]}   # loan1 30+ at M1 then cures; loan2 30+ at M2
    snaps = [{"loan_key": F.lk(i), "snapshot_month_end": m, "dpd": str(dpd[i][j])} for i in range(1, 5) for j, m in enumerate(months)]
    if gap_loan:  # loan 5: observed M0, missing M1, observed M2 -> unknown from M1
        snaps += [{"loan_key": F.lk(5), "snapshot_month_end": months[0]}, {"loan_key": F.lk(5), "snapshot_month_end": months[2], "dpd": "40"}]
    else:
        customers, loans = customers[:4], loans[:4]
    return F.publish(ws, tmp_path, customers, loans, snaps)


def test_M08_vintage_cumulative_and_current(tmp_path):
    ws = F.workspace()
    ds = _vintage_fixture(ws, tmp_path)
    rows, _ = E.vintage(F.ctx_for(ds), min_n=1)
    g = {r["mob"]: r for r in rows}
    assert set(g) == {0, 1, 2}                                    # only matured MOBs exist
    assert g[0]["cum_rate"] == 0
    assert g[1]["cum_rate"] == Decimal("0.25")                    # 1 of 4
    assert g[2]["cum_rate"] == Decimal("0.5")                     # loan1 cured but stays counted; loan2 added
    assert g[1]["cur_rate"] == Decimal("0.25") and g[2]["cur_rate"] == Decimal("0.25")


def test_M08_vintage_gap_is_unknown_not_normal_and_immature_blank(tmp_path):
    ws = F.workspace()
    ds = _vintage_fixture(ws, tmp_path, gap_loan=True)
    rows, _ = E.vintage(F.ctx_for(ds), min_n=1, as_of="2026-02-28")
    g = {r["mob"]: r for r in rows}
    assert set(g) == {0, 1}                                       # as_of earlier: M2 immature -> not produced
    assert g[1]["cum_known"] == 4 and g[1]["cum_unknown"] == 1    # gap loan excluded from denominator
    assert g[1]["cum_rate"] == Decimal("0.25")


def test_time_travel_future_data_does_not_change_history(tmp_path):
    ws = F.workspace()
    full = _vintage_fixture(ws, tmp_path)
    ws2 = F.workspace()
    customers = [{"customer_key": F.ck(i)} for i in range(1, 5)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2026-01-10"} for i in range(1, 5)]
    dpd = {1: [0, 30], 2: [0, 0], 3: [0, 0], 4: [0, 0]}
    snaps = [{"loan_key": F.lk(i), "snapshot_month_end": m, "dpd": str(dpd[i][j])} for i in range(1, 5) for j, m in enumerate(["2026-01-31", "2026-02-28"])]
    truncated = F.publish(ws2, tmp_path, customers, loans, snaps)
    a, _ = E.vintage(F.ctx_for(full), min_n=1, as_of="2026-02-28")
    b, _ = E.vintage(F.ctx_for(truncated), min_n=1, as_of="2026-02-28")
    strip = lambda rows: [{k: v for k, v in r.items()} for r in rows]  # noqa: E731
    assert strip(a) == strip(b)
    pa, _ = E.portfolio(F.ctx_for(full), as_of="2026-02-28", min_n=1)
    pb, _ = E.portfolio(F.ctx_for(truncated), as_of="2026-02-28", min_n=1)
    assert pa == pb


def _segment_fixture(ws, tmp_path, sizes, events):
    customers, loans, snaps = [], [], []
    i = 0
    for g, (n, ev) in enumerate(zip(sizes, events, strict=True)):
        for k in range(n):
            i += 1
            customers.append({"customer_key": F.ck(i)})
            loans.append({"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": f"{2023 + g}-02-10"})
            snaps.append({"loan_key": F.lk(i), "snapshot_month_end": "2026-01-31", "dpd": "40" if k < ev else "0"})
    return F.publish(ws, tmp_path, customers, loans, snaps)


def test_M12_group_suppression_n29_and_complementary(tmp_path):
    ws = F.workspace()
    ds = _segment_fixture(ws, tmp_path, [29, 30, 40], [3, 3, 4])
    res, _ = E.segments(F.ctx_for(ds), "cohort_quarter")
    rows = {r["group_key"]: r for r in res["rows"]}
    assert rows["2023-Q1"]["suppressed"] == "MIN_N" and rows["2023-Q1"]["rate"] is None and rows["2023-Q1"]["n"] is None
    # only one primary-suppressed cell + visible total => next smallest (n=30) complementary-suppressed
    assert rows["2024-Q1"]["suppressed"] == "COMPLEMENTARY" and rows["2024-Q1"]["events"] is None
    assert rows["2025-Q1"]["suppressed"] is None and rows["2025-Q1"]["rate"] == Decimal("0.1")
    lo, hi = rows["2025-Q1"]["ci_low"], rows["2025-Q1"]["ci_high"]
    assert 0 <= lo < 0.1 < hi <= 1


def test_M12_baseline_zero_relative_is_na(tmp_path):
    ws = F.workspace()
    ds = _segment_fixture(ws, tmp_path, [30, 31], [0, 0])
    res, _ = E.segments(F.ctx_for(ds), "cohort_quarter")
    assert res["baseline"]["rate"] == 0
    assert all(r["rel"] is None for r in res["rows"] if not r["suppressed"])


def test_M13_data_quality_explicit_denominators(tmp_path):
    ws = F.workspace()
    customers = [{"customer_key": F.ck(1)}, {"customer_key": F.ck(2), "monthly_verified_income": ""}]
    loans = [{"loan_key": F.lk(1), "customer_key": F.ck(1)}, {"loan_key": F.lk(2), "customer_key": F.ck(2)}]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": "2026-01-31"}, {"loan_key": F.lk(1), "snapshot_month_end": "2026-02-28"},
             {"loan_key": F.lk(2), "snapshot_month_end": "2026-01-31", "dpd": ""}]  # loan2 missing Feb
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    rows, _ = E.data_quality(F.ctx_for(ds), min_n=1)
    by = {(r["metric"], r["product"], str(r["month"])): r for r in rows}
    inc = by[("income_missing_or_zero", "ALL", "None")]
    assert (inc["numerator"], inc["denominator"]) == (1, 2)
    gap = by[("missing_month_after_open", "PERSONAL_LOAN", "2026-02-28")]
    assert (gap["numerator"], gap["denominator"]) == (1, 2) and gap["rate"] == Decimal("0.5")
    dpd = by[("dpd_missing_open_rows", "PERSONAL_LOAN", "None")]
    assert (dpd["numerator"], dpd["denominator"]) == (1, 3)


def test_M11_first_payment_delinquency_proxy_hand_values(tmp_path):
    """4 loans originated 2026-01 with first due 2026-02-10 -> window Feb/Mar/Apr month-ends.
    L1: 30+ at Mar (event)  L2: clean (non-event)  L3: missing Mar row (unknown)  L4: charged off in Feb? no -> closed at Feb (known, non-event).
    L5: originated 2026-03, first due 2026-04 -> window ends Jun > as_of (immature)."""
    ws = F.workspace()
    customers = [{"customer_key": F.ck(i)} for i in range(1, 6)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2026-01-10"} for i in range(1, 5)]
    loans.append({"loan_key": F.lk(5), "customer_key": F.ck(5), "origination_date": "2026-03-10"})
    fd = {"first_due_date": "2026-02-10"}
    months = ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]
    snaps = []
    for i, dpds in [(1, [0, 0, 35, 0]), (2, [0, 0, 0, 0])]:
        snaps += [{"loan_key": F.lk(i), "snapshot_month_end": m, "dpd": str(d), **fd} for m, d in zip(months, dpds, strict=True)]
    snaps += [{"loan_key": F.lk(3), "snapshot_month_end": m, **fd} for m in ("2026-01-31", "2026-02-28", "2026-04-30")]
    snaps += [{"loan_key": F.lk(4), "snapshot_month_end": "2026-01-31", **fd},
              {"loan_key": F.lk(4), "snapshot_month_end": "2026-02-28", "account_state": "CLOSED", "principal_balance": "0.00", **fd}]
    snaps += [{"loan_key": F.lk(5), "snapshot_month_end": m, "first_due_date": "2026-04-10"} for m in ("2026-03-31", "2026-04-30")]
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    res, _ = E.first_payment_default(F.ctx_for(ds), min_n=1)
    jan = next(r for r in res["rows"] if str(r["cohort"]) == "2026-01-31")
    assert (jan["loans"], jan["eligible"], jan["events"], jan["unknown"], jan["immature"]) == (4, 3, 1, 1, 0)
    assert jan["rate"] == Decimal(1) / Decimal(3)
    mar = next(r for r in res["rows"] if str(r["cohort"]) == "2026-03-31")
    assert (mar["eligible"], mar["immature"], mar["rate"]) == (0, 1, None)


def test_M08_confirmed_event_then_gap_stays_counted(tmp_path):
    """Analyst review 2026-11-29: a loan that is already 30+ must not leave numerator/denominator when a later
    month is missing (ever-30+ is settled). Hand values: 4 loans, loan1 30+ at M1, its M2 snapshot missing."""
    ws = F.workspace()
    customers = [{"customer_key": F.ck(i)} for i in range(1, 5)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2026-01-10"} for i in range(1, 5)]
    months = ["2026-01-31", "2026-02-28", "2026-03-31"]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": months[0], "dpd": "0"},
             {"loan_key": F.lk(1), "snapshot_month_end": months[1], "dpd": "40"}]
    snaps += [{"loan_key": F.lk(i), "snapshot_month_end": m, "dpd": "0"} for i in range(2, 5) for m in months]
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    g = {r["mob"]: r for r in E.vintage(F.ctx_for(ds), min_n=1)[0]}
    assert g[1]["cum_rate"] == Decimal("0.25")
    assert (g[2]["cum_known"], g[2]["cum_unknown"], g[2]["cum_rate"]) == (4, 0, Decimal("0.25"))   # was 3 / 1 / 0


def test_M11_confirmed_event_then_gap_is_an_event_not_unknown(tmp_path):
    """First due 2026-02 -> window Feb/Mar/Apr. Loan1 35 DPD in Feb, then no snapshots; loans 2-4 clean."""
    ws = F.workspace()
    customers = [{"customer_key": F.ck(i)} for i in range(1, 5)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2026-01-10"} for i in range(1, 5)]
    fd = {"first_due_date": "2026-02-10"}
    months = ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": m, "dpd": d, **fd} for m, d in (("2026-01-31", "0"), ("2026-02-28", "35"))]
    snaps += [{"loan_key": F.lk(i), "snapshot_month_end": m, "dpd": "0", **fd} for i in range(2, 5) for m in months]
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    res, _ = E.first_payment_default(F.ctx_for(ds), min_n=1)
    jan = next(r for r in res["rows"] if str(r["cohort"]) == "2026-01-31")
    assert (jan["eligible"], jan["events"], jan["unknown"]) == (4, 1, 0)                            # was 3 / 0 / 1
    assert jan["rate"] == Decimal("0.25")


def test_M12_history_band_missing_months_are_not_a_clean_history(tmp_path):
    """Loan A: observed Dec/Jan/Feb with dpd 0 -> '1:0'. Loan B: only Dec observed (Jan/Feb missing) -> incomplete, not '1:0'."""
    ws = F.workspace()
    customers = [{"customer_key": F.ck(i)} for i in (1, 2)]
    loans = [{"loan_key": F.lk(i), "customer_key": F.ck(i), "origination_date": "2025-12-10"} for i in (1, 2)]
    snaps = [{"loan_key": F.lk(1), "snapshot_month_end": m, "dpd": "0"} for m in ("2025-12-31", "2026-01-31", "2026-02-28", "2026-03-31")]
    snaps += [{"loan_key": F.lk(2), "snapshot_month_end": m, "dpd": "0"} for m in ("2025-12-31", "2026-03-31")]
    ds = F.publish(ws, tmp_path, customers, loans, snaps)
    res, _ = E.segments(F.ctx_for(ds), "history_band", "ALL", "2026-03-31", min_n=1)
    groups = {r["group_key"]: r["n"] for r in res["rows"]}
    assert groups == {"1:0": 1, "4:前期資料不完整": 1}
