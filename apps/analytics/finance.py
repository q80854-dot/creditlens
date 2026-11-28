"""Pure Decimal finance helpers (independently tested against hand calculations)."""
from decimal import Decimal, getcontext

getcontext().prec = 34


def amortized_payment(principal: Decimal, annual_rate: Decimal | None, n_months: int | None) -> Decimal | None:
    """P*r/(1-(1+r)^(-n)), r = annual/12; r == 0 => P/n. Missing parameters => None (not simulated)."""
    if principal is None or annual_rate is None or not n_months or n_months <= 0:
        return None
    p, r = Decimal(principal), Decimal(annual_rate) / 12
    if r == 0:
        return p / n_months
    return p * r / (1 - (1 + r) ** (-n_months))


def dbr_proxy(unsecured_balance, monthly_income):
    if unsecured_balance is None or not monthly_income:
        return None
    return Decimal(unsecured_balance) / Decimal(monthly_income)


def debt_service_ratio(monthly_payment, monthly_income):
    if monthly_payment is None or not monthly_income:
        return None
    return Decimal(monthly_payment) / Decimal(monthly_income)
