"""CSV import contract v1 (spec 4.3). Fixed headers, fixed types, unknown columns rejected."""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

SCHEMA_VERSION = "v1"
CUSTOMER_KEY = re.compile(r"^SYN-C\d{6,7}$")
LOAN_KEY = re.compile(r"^SYN-L\d{6,7}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DEC = re.compile(r"^\d{1,16}(\.\d{1,2})?$")
_RATE = re.compile(r"^\d(\.\d{1,6})?$")
_INT = re.compile(r"^\d{1,5}$")
# Suspected real personal data patterns (never echoed back)
PII_PATTERNS = [
    re.compile(r"[A-Z][12]\d{8}"),          # Taiwan national ID
    re.compile(r"[A-Z][A-D89]\d{8}"),       # resident certificate formats
    re.compile(r"^09\d{8}$"),               # mobile phone
    re.compile(r"@"),                        # e-mail
    re.compile(r"\d{3,4}-\d{6,8}"),          # landline / account-like
]
PRODUCTS = {"PERSONAL_LOAN", "CREDIT_CARD", "MORTGAGE"}
RATE_TYPES = {"FIXED", "FLOATING", "UNKNOWN"}
STATES = {"OPEN", "CLOSED", "CHARGED_OFF"}


class FieldError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _date(v):
    if not _DATE.match(v):
        raise FieldError("INVALID_DATE")
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise FieldError("INVALID_DATE") from None
    if not (1900 <= d.year <= 2100):
        raise FieldError("DATE_OUT_OF_RANGE")  # also keeps month arithmetic away from date.max (found by fuzzing)
    return d


def _month_end(v):
    d = _date(v)
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    if (nxt - d).days != 1:
        raise FieldError("NOT_MONTH_END")
    return d


def _amount(v):
    if not _DEC.match(v):
        raise FieldError("INVALID_AMOUNT")  # negatives, formulas, exponents, separators all rejected
    try:
        return Decimal(v)
    except InvalidOperation:
        raise FieldError("INVALID_AMOUNT") from None


def _rate(v):
    if not _RATE.match(v):
        raise FieldError("INVALID_RATE")
    r = Decimal(v)
    if r > 1:
        raise FieldError("RATE_OUT_OF_RANGE")
    return r


def _int(maxv):
    def f(v):
        if not _INT.match(v):
            raise FieldError("INVALID_INTEGER")
        i = int(v)
        if i > maxv:
            raise FieldError("INTEGER_OUT_OF_RANGE")
        return i
    return f


def _enum(allowed):
    def f(v):
        if v not in allowed:
            raise FieldError("INVALID_ENUM")
        return v
    return f


def _regex(rx, code):
    def f(v):
        if not rx.match(v):
            raise FieldError(code)
        return v
    return f


def _currency(v):
    if v != "TWD":
        raise FieldError("UNSUPPORTED_CURRENCY")
    return v


@dataclass(frozen=True)
class Col:
    name: str
    parse: object
    required: bool = True


SCHEMAS = {
    "customers": {
        "table": "stg_customer",
        "unique": ("customer_key",),
        "cols": [
            Col("customer_key", _regex(CUSTOMER_KEY, "INVALID_CUSTOMER_KEY")),
            Col("monthly_verified_income", _amount, False),
            Col("income_as_of_date", _date, False),
            Col("unsecured_balance", _amount, False),
            Col("monthly_debt_payment", _amount, False),
        ],
    },
    "loans": {
        "table": "stg_loan",
        "unique": ("loan_key",),
        "cols": [
            Col("loan_key", _regex(LOAN_KEY, "INVALID_LOAN_KEY")),
            Col("customer_key", _regex(CUSTOMER_KEY, "INVALID_CUSTOMER_KEY")),
            Col("product", _enum(PRODUCTS)),
            Col("origination_date", _date),
            Col("original_amount", _amount),
            Col("annual_rate", _rate, False),
            Col("rate_type", _enum(RATE_TYPES)),
            Col("term_months", _int(600), False),
            Col("collateral_value", _amount, False),
            Col("collateral_valuation_date", _date, False),
            Col("currency", _currency),
        ],
    },
    "monthly_snapshots": {
        "table": "stg_monthly_snapshot",
        "unique": ("loan_key", "snapshot_month_end"),
        "cols": [
            Col("loan_key", _regex(LOAN_KEY, "INVALID_LOAN_KEY")),
            Col("snapshot_month_end", _month_end),
            Col("principal_balance", _amount),
            Col("remaining_term_months", _int(600), False),
            Col("current_annual_rate", _rate, False),
            Col("amount_due", _amount),
            Col("amount_paid", _amount),
            Col("dpd", _int(3650), False),
            Col("account_state", _enum(STATES)),
            Col("first_due_date", _date, False),
            Col("payment_due_date", _date, False),
        ],
    },
    "customer_monthly_snapshots": {
        "table": "stg_customer_monthly_snapshot",
        "unique": ("customer_key", "snapshot_month_end"),
        "cols": [
            Col("customer_key", _regex(CUSTOMER_KEY, "INVALID_CUSTOMER_KEY")),
            Col("snapshot_month_end", _month_end),
            Col("verified_monthly_income", _amount, False),
            Col("unsecured_balance", _amount, False),
            Col("monthly_debt_payment", _amount, False),
            Col("card_limit", _amount, False),
            Col("card_balance", _amount, False),
        ],
    },
}
KINDS = list(SCHEMAS)
KIND_LABELS = {"customers": "客戶", "loans": "貸款", "monthly_snapshots": "貸款月快照", "customer_monthly_snapshots": "客戶月快照"}


def header(kind):
    return [c.name for c in SCHEMAS[kind]["cols"]]
