"""Pure-function financial checks; expected values are hand calculations (spec §10)."""
from decimal import Decimal

import pytest

from apps.analytics.engine import ratio, wilson
from apps.analytics.finance import amortized_payment, dbr_proxy, debt_service_ratio

pytestmark = pytest.mark.fin


def test_zero_rate_amortization_is_principal_over_n():
    assert amortized_payment(Decimal("120000"), Decimal("0"), 12) == Decimal("10000")


def test_positive_rate_amortization_matches_independent_formula():
    # P=100,000, 12% p.a., 12 months -> i=0.01; 1000/(1-1.01^-12) = 8884.8788...
    # 1.01^12 = 1.1268250301319698 (hand / calculator); payment = 1000 * 1.12682503 / 0.12682503
    expected = Decimal("1000") * Decimal("1.1268250301319698") / Decimal("0.1268250301319698")
    got = amortized_payment(Decimal("100000"), Decimal("0.12"), 12)
    assert abs(got - expected) < Decimal("0.000001")
    assert got.quantize(Decimal("0.01")) == Decimal("8884.88")


@pytest.mark.parametrize("rate,n", [(None, 12), (Decimal("0.05"), None), (Decimal("0.05"), 0)])
def test_missing_parameters_are_not_simulated(rate, n):
    assert amortized_payment(Decimal("1000"), rate, n) is None


def test_dbr_and_dsr_hand_values():
    assert dbr_proxy(Decimal("600000"), Decimal("50000")) == Decimal("12")
    assert debt_service_ratio(Decimal("15000"), Decimal("50000")) == Decimal("0.3")
    shocked = Decimal("50000") * Decimal("0.8")
    assert shocked == Decimal("40000")
    assert dbr_proxy(Decimal("600000"), shocked) == Decimal("15")
    assert debt_service_ratio(Decimal("15000"), shocked) == Decimal("0.375")


@pytest.mark.parametrize("inc", [None, Decimal("0")])
def test_zero_or_missing_income_is_na(inc):
    assert dbr_proxy(Decimal("600000"), inc) is None
    assert debt_service_ratio(Decimal("15000"), inc) is None


def test_zero_denominator_is_none_not_zero():
    assert ratio(0, 0) is None
    assert ratio(5, None) is None
    assert ratio(0, 10) == 0


def test_wilson_interval_known_value_and_bounds():
    lo, hi = wilson(10, 100)  # textbook: 0.0552 - 0.1744
    assert round(lo, 4) == 0.0552 and round(hi, 4) == 0.1744
    for ev, n in [(0, 30), (30, 30), (1, 1), (0, 1)]:
        lo, hi = wilson(ev, n)
        assert 0.0 <= lo <= hi <= 1.0
    assert wilson(0, 0) == (None, None)


@pytest.mark.parametrize("pp,rel,expected", [(7.58, 1.66, "HIGH"), (1.28, 2.7, "MEDIUM"), (0.9, 3.6, "LOW"), (2.5, 2.1, "HIGH"), (3.3, 1.2, "MEDIUM")])
def test_alert_severity_combines_absolute_and_relative(pp, rel, expected):
    from apps.alerts.rules import severity
    assert severity(pp, rel) == expected
