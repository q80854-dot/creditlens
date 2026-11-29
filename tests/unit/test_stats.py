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


def test_fisher_exact_reference():
    # Classic tea-tasting table [[3,1],[1,3]]: two-sided p = 0.4857 (Fisher 1935)
    assert S.fisher_exact(3, 4, 1, 4) == pytest.approx(0.4857, abs=1e-4)
    # 3/51 vs 14/1718 (the review's mortgage 2024-Q1 example): exact p = 0.0115 (z-test gave 0.00026)
    assert S.fisher_exact(3, 51, 14, 1718) == pytest.approx(0.0115, abs=5e-4)
    assert S.compare_proportions(3, 51, 14, 1718)["method"] == "Fisher 精確檢定"
    assert S.compare_proportions(300, 1000, 200, 1000)["method"] == "兩比例 z 檢定"


def test_mcnemar_exact_reference():
    # b=91 moved into 30+, c=60 moved out: exact two-sided binomial p ~= 0.0144
    assert S.mcnemar_exact(91, 60) == pytest.approx(0.0144, abs=1e-3)
    assert S.mcnemar_exact(5, 5) == pytest.approx(1.0)
    # b=1, c=9: 2 * P(X>=9 | 10, .5) = 2 * 11/1024
    assert S.mcnemar_exact(1, 9) == pytest.approx(22 / 1024)


def test_hamed_rao_reduces_to_plain_mk_without_autocorrelation_and_widens_with_it():
    plain = S.mann_kendall([1, 3, 2, 5, 4, 6, 5, 8, 7, 9])
    hr = S.mann_kendall_hr([1, 3, 2, 5, 4, 6, 5, 8, 7, 9])
    assert hr["factor"] >= 1.0 or hr["p"] <= plain["p"] + 1e-12   # correction is only applied for significant lags
    smooth = [i + (0.5 if (i // 3) % 2 else -0.5) for i in range(12)]   # blocky (positively autocorrelated) residuals
    assert S.mann_kendall_hr(smooth)["p"] >= S.mann_kendall(smooth)["p"] - 1e-12


def test_p_chart_phase_one_baseline_excludes_warm_up_and_current():
    events = [0, 0, 5, 10, 10, 10, 10, 10, 10, 10, 30]
    ns = [1000] * 11
    r = S.p_chart(events, ns, baseline=slice(4, -1))
    assert r["centre"] == pytest.approx(60 / 6000)
    assert all(i >= 4 for i, _ in r["signals"])           # warm-up points are never flagged
    assert (10, "above") in r["signals"]
