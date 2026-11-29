"""Accuracy at scale: SQL engine vs INDEPENDENT Python reference (tests/reference) on many synthetic
datasets (different seeds, sizes and data-defect profiles). Counts and NUMERIC sums must match exactly;
percentiles (double precision in PostgreSQL) to 1e-9 relative."""
import math
from decimal import Decimal

import pytest

from apps.analytics import engine as E
from apps.datasets.importer import import_directory
from apps.datasets.synthetic import generate
from tests import factories as F
from tests.reference.reference_metrics import Ref

pytestmark = pytest.mark.fin

PROFILES = [
    # (seed, customers, kwargs)
    (1, 600, {}),
    (2, 900, {"missing_rate": 0.05, "dpd_missing_rate": 0.03}),                 # heavy gaps / missing dpd
    (3, 700, {"income_missing_rate": 0.2}),                                     # many N/A incomes
    (4, 800, {"anomaly": False, "feed_gap": False}),
    (5, 1200, {"missing_rate": 0.0, "dpd_missing_rate": 0.0, "income_missing_rate": 0.0}),  # perfectly clean
    (42, 2000, {}),
]


def close(a, b, rel=1e-9):
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=1e-12)


@pytest.fixture(scope="module", params=PROFILES, ids=[f"seed{p[0]}-n{p[1]}" for p in PROFILES])
def case(request, django_db_blocker, tmp_path_factory):
    seed, n, kw = request.param
    with django_db_blocker.unblock():
        ws = F.workspace()
        paths = generate(tmp_path_factory.mktemp(f"acc{seed}"), n_customers=n, extra_loans=n // 5, seed=seed, **kw)
        ds = import_directory(ws.pk, f"acc-{seed}", paths, "test", seed=seed)
        return F.ctx_for(ds), Ref(paths)


def test_portfolio_matches_reference(case):
    ctx, ref = case
    checked = 0
    for product in E.PRODUCTS:
        for as_of in (ctx.months[-1], ctx.months[len(ctx.months) // 2]):
            _, rows, _ = E.execute(ctx, "portfolio_monthly", {"product": product, "as_of": as_of})
            exp = ref.portfolio(product, as_of)
            assert len(rows) == len(exp)
            for a, b in zip(rows, exp, strict=True):
                for k, v in b.items():
                    assert a[k] == v, (product, as_of, k, a[k], v)
                    checked += 1
    assert checked > 1000


def test_vintage_matches_reference(case):
    ctx, ref = case
    for product in ("ALL", "PERSONAL_LOAN", "CREDIT_CARD"):
        for as_of in (ctx.months[-1], ctx.months[-5]):
            _, rows, _ = E.execute(ctx, "vintage_by_cohort", {"product": product, "as_of": as_of})
            exp = ref.vintage(product, as_of)
            got = {(r["cohort"], r["mob"]): r for r in rows}
            assert set(got) == set(exp), (product, as_of)
            for key, e in exp.items():
                for k in ("cohort_n", "cum_known", "cum_events", "cum_closed", "cum_unknown", "open_known", "cur30"):
                    assert got[key][k] == e.get(k, 0), (product, as_of, key, k)


def test_roll_rate_matches_reference(case):
    ctx, ref = case
    for product in E.PRODUCTS:
        for obs in ctx.months[-6:-1]:
            _, rows, _ = E.execute(ctx, "roll_rate", {"product": product, "obs_month": obs})
            got = {(r["from_state"], r["to_state"]): r["accounts"] for r in rows}
            assert got == ref.roll(obs, product), (product, obs)


@pytest.mark.parametrize("dimension", list(E.GROUP_EXPRS))
def test_group_cells_match_reference(case, dimension):
    ctx, ref = case
    for as_of in (ctx.months[-1], ctx.months[-7]):
        _, rows, _ = E.execute(ctx, "group_event_rate", {"dimension": dimension, "as_of": as_of})
        got = {(r["group_key"], r["product"]): (r["n"], r["events"]) for r in rows}
        assert got == ref.groups(dimension, as_of), (dimension, as_of)


def test_data_quality_matches_reference(case):
    ctx, ref = case
    _, rows, _ = E.execute(ctx, "data_quality", {"as_of": ctx.months[-1]})
    got = {(r["metric"], r["product"], r["month"]): (r["numerator"], r["denominator"]) for r in rows}
    assert got == ref.data_quality(ctx.months[-1])


@pytest.mark.parametrize("inc,rate", [("0", "0"), ("20", "0"), ("30", "200"), ("10", "100")])
def test_dbr_stress_matches_reference(case, inc, rate):
    ctx, ref = case
    _, rows, _ = E.execute(ctx, "dbr_stress", {"income_shock": inc, "rate_shock": rate, "as_of": ctx.months[-1]})
    exp = ref.dbr_stress(ctx.months[-1], E.INCOME_SHOCKS[inc], E.RATE_SHOCKS[rate])
    got = {r["band"]: r for r in rows}
    assert set(got) == set(exp)
    for band, e in exp.items():
        for k, v in e.items():
            if k.endswith(("median", "p90")):
                assert close(got[band][k], v), (band, k, got[band][k], v)
            else:
                assert got[band][k] == v, (band, k, got[band][k], v)


def test_first_payment_default_matches_reference(case):
    ctx, ref = case
    for product in E.PRODUCTS:
        for as_of in (ctx.months[-1], ctx.months[-6]):
            _, rows, _ = E.execute(ctx, "first_payment_default", {"product": product, "as_of": as_of})
            got = {(r["cohort"], r["product"]): {k: r[k] for k in ("loans", "eligible", "events", "unknown", "immature")} for r in rows}
            exp = {k: {f: v.get(f, 0) for f in ("loans", "eligible", "events", "unknown", "immature")} for k, v in ref.fpd(product, as_of).items()}
            assert got == exp, (product, as_of)


def test_engine_rates_consistent_with_counts(case):
    """Post-processing (ratios, N/A, suppression) never invents values: every shown rate == events/denominator."""
    ctx, _ = case
    rows, _ = E.portfolio(ctx)
    for r in rows:
        if r["dpd_known_accounts"]:
            assert r["rate30_accounts"] == Decimal(r["dpd30_accounts"]) / Decimal(r["dpd_known_accounts"])
        else:
            assert r["rate30_accounts"] is None
    seg, _ = E.segments(ctx, "cohort_quarter")
    for r in seg["rows"]:
        if r["suppressed"]:
            assert r["rate"] is None and r["events"] is None
        else:
            assert r["n"] >= 30 and r["rate"] == Decimal(r["events"]) / Decimal(r["n"]) and 0 <= r["ci_low"] <= r["ci_high"] <= 1
    roll, _ = E.roll_rate(ctx)
    for m in roll["matrix"]:
        if not m["suppressed"]:
            assert abs(m["row_sum"] - 1) < Decimal("1e-20")


MUTATIONS = [
    # wrong threshold (the exact-boundary case dpd == 30 is pinned by the hand-calculated fixture test_M01_M02_M03)
    ("portfolio_monthly", "s.dpd >= 30)                        AS dpd30_accounts", "s.dpd >= 60)                        AS dpd30_accounts"),
    ("vintage_by_cohort", "AND NOT (s.account_state = 'OPEN' AND s.dpd IS NULL)", ""),                        # gaps treated as observed
    ("roll_rate", "WHEN n.loan_key IS NULL THEN 'UNKNOWN'", "WHEN n.loan_key IS NULL THEN 'CLOSED'"),        # missing => closed
    ("dbr_stress", "(c.inc * (1 - %(income_shock)s))", "(c.inc)"),                                          # shock ignored
]


@pytest.mark.parametrize("template,old,new", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_crosscheck_detects_injected_bugs(case, monkeypatch, template, old, new):
    """Mutation check: a deliberately wrong SQL definition MUST make the cross-check fail."""
    ctx, ref = case
    if template in ("vintage_by_cohort", "roll_rate") and ctx.dataset.seed == 5:
        pytest.skip("clean profile has no missing data, so a missing-data mutation is not observable (by construction)")
    original = E.load_sql
    src = original(template)
    assert old in src
    monkeypatch.setattr(E, "load_sql", lambda name: src.replace(old, new) if name == template else original(name))
    if template == "portfolio_monthly":
        _, rows, _ = E.execute(ctx, template, {"product": "ALL"})
        exp = ref.portfolio("ALL", ctx.months[-1])
        assert any(a["dpd30_accounts"] != b["dpd30_accounts"] for a, b in zip(rows, exp, strict=True))
    elif template == "vintage_by_cohort":
        _, rows, _ = E.execute(ctx, template, {"product": "ALL"})
        exp = ref.vintage("ALL", ctx.months[-1])
        got = {(r["cohort"], r["mob"]): r for r in rows}
        assert any(got[k]["cum_known"] != v.get("cum_known", 0) or got[k]["open_known"] != v.get("open_known", 0) for k, v in exp.items())
    elif template == "roll_rate":
        _, rows, _ = E.execute(ctx, template, {"obs_month": ctx.months[-2]})
        got = {(r["from_state"], r["to_state"]): r["accounts"] for r in rows}
        assert got != ref.roll(ctx.months[-2], "ALL")
    else:
        _, rows, _ = E.execute(ctx, template, {"income_shock": "30", "as_of": ctx.months[-1]})
        exp = ref.dbr_stress(ctx.months[-1], E.INCOME_SHOCKS["30"], Decimal(0))
        allrow = next(r for r in rows if r["band"] == "ALL")
        assert not close(allrow["dbr_s_median"], exp["ALL"]["dbr_s_median"])
