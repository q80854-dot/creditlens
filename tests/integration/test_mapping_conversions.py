"""Regression tests for field-mapping conversions found in the analyst/security review (2026-11-29)."""
from decimal import Decimal

import pytest

from apps.datasets.mapping import Converter, MappingError


def test_percent_sign_always_divides_by_100():
    assert Converter({"rate_unit": "decimal"}).rate("0.5%") == Decimal("0.005000")     # was 0.5 (= 50%)
    assert Converter({"rate_unit": "percent"}).rate("3.2%") == Decimal("0.032000")
    assert Converter({"rate_unit": "percent"}).rate("3.2") == Decimal("0.032000")
    assert Converter({"rate_unit": "decimal"}).rate("0.032") == Decimal("0.032000")


@pytest.mark.parametrize("bad", ["1,2,3", "12,34.5", ",123", "1,23"])
def test_malformed_thousands_rejected(bad):
    with pytest.raises(MappingError):
        Converter({"thousands": True}).amount(bad)


def test_wellformed_thousands_and_no_option():
    assert Converter({"thousands": True}).amount("1,234,567.89") == Decimal("1234567.89")
    with pytest.raises(MappingError):
        Converter({}).amount("1,234")                 # comma without the option is never silently stripped
