"""Statistical functions checked against published / textbook reference values (not against themselves)."""
import math

import pytest

from apps.analytics import stats as S


def test_chi2_sf_matches_table_critical_values():
    # critical values at alpha = 0.05 and 0.01 from standard chi-square tables
    assert S.chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-6)
    assert S.chi2_sf(5.991465, 2) == pytest.approx(0.05, abs=1e-6)
    assert S.chi2_sf(11.0705, 5) == pytest.approx(0.05, abs=1e-5)
    assert S.chi2_sf(23.2093, 10) == pytest.approx(0.01, abs=1e-5)
    assert S.chi2_sf(0, 3) == 1.0


def test_normal_tail():
    assert 2 * S.norm_sf(1.959964) == pytest.approx(0.05, abs=1e-7)
    assert S.norm_sf(0) == pytest.approx(0.5)


def test_wilson_reference():
    # Newcombe (1998) Table I example: 81/263 -> 0.2553 to 0.3662
    lo, hi = S.wilson(81, 263)
    assert lo == pytest.approx(0.2553, abs=1e-4) and hi == pytest.approx(0.3662, abs=1e-4)


def test_newcombe_hybrid_score_difference_ci():
    # Newcombe (1998) Statistics in Medicine 17:873, example (e): 56/70 vs 48/80 -> diff 0.2000, 95% CI 0.0524 to 0.3339
    r = S.two_proportions(56, 70, 48, 80)
    assert r["diff"] == pytest.approx(0.2)
    assert r["ci"][0] == pytest.approx(0.0524, abs=1e-4) and r["ci"][1] == pytest.approx(0.3339, abs=1e-4)


def test_two_proportion_z_test():
    # 30/100 vs 20/100: pooled p = 0.25, z = 0.1 / sqrt(0.25*0.75*0.02) = 1.63299, two-sided p = 0.1025
    r = S.two_proportions(30, 100, 20, 100)
    assert r["z"] == pytest.approx(1.63299, abs=1e-5) and r["p"] == pytest.approx(0.10247, abs=1e-4)


def test_chi_square_groups_and_cramers_v():
    # 2x3 table events/n = 10/100, 20/100, 30/100; expected 20 events / 80 non-events per group:
    # chi2 = 100/20 + 0 + 100/20 + 100/80 + 0 + 100/80 = 12.5, df 2, p = exp(-12.5/2), V = sqrt(12.5/300)
    r = S.chi_square_groups([(10, 100), (20, 100), (30, 100)])
    assert r["stat"] == pytest.approx(12.5) and r["df"] == 2
    assert r["p"] == pytest.approx(math.exp(-6.25), rel=1e-9)     # df=2 has the closed form p = exp(-x/2)
    assert r["cramers_v"] == pytest.approx(math.sqrt(12.5 / 300))


def test_benjamini_hochberg_reference():
    # Benjamini & Hochberg style worked example
    p = [0.01, 0.04, 0.03, 0.005]
    q = S.benjamini_hochberg(p)
    assert q == pytest.approx([0.02, 0.04, 0.04, 0.02])


def test_mann_kendall_reference():
    r = S.mann_kendall([1, 2, 3, 4, 5])
    # S = 10, Var = 5*4*15/18 = 16.667, z = (10-1)/4.0825 = 2.2045, p = 0.0275
    assert r["s"] == 10 and r["z"] == pytest.approx(2.2045, abs=1e-4) and r["p"] == pytest.approx(0.0275, abs=1e-4)
    assert r["sen_slope"] == pytest.approx(1.0)
    flat = S.mann_kendall([3, 1, 3, 1, 3, 1])
    assert flat["p"] > 0.5
    assert S.mann_kendall([1, 2, None]) is None


def test_p_chart_limits_and_signals():
    events = [10] * 10 + [30]
    ns = [1000] * 11
    r = S.p_chart(events, ns)
    pbar = 130 / 11000
    assert r["centre"] == pytest.approx(pbar)
    assert r["points"][0]["ucl"] == pytest.approx(pbar + 3 * math.sqrt(pbar * (1 - pbar) / 1000))
    assert (10, "above") in r["signals"]
    up = S.p_chart([10, 11, 12, 13, 14, 15, 16], [1000] * 7)
    assert any(kind == "trend_up" for _, kind in up["signals"])
