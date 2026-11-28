import csv
import itertools
import secrets
import time
import uuid
from pathlib import Path

from django.test import Client

from apps.accounts import services
from apps.accounts.models import Membership, User, Workspace
from apps.core.db import workspace_context
from apps.datasets.importer import import_directory
from apps.datasets.schemas import header

_ip = itertools.count(10)
PASSWORD = "correct-horse-battery-staple-42"


def uid(prefix="t"):
    return f"{prefix}{uuid.uuid4().hex[:10]}"


def workspace(name=None):
    return Workspace.objects.create(name=name or uid("ws-"))


def user(role=None, ws=None, admin=False, mfa=False, password=PASSWORD):
    u = User.objects.create_user(uid("u"), password, is_system_admin=admin)
    if role:
        Membership.objects.create(user=u, workspace=ws, role=role)
    secret = codes = None
    if mfa or u.mfa_required:
        secret = services.create_totp(u, confirmed=True)
        codes = services.generate_recovery_codes(u)
    u.totp_secret, u.recovery = secret, codes
    return u


def client(ip=None, **kw):
    n = next(_ip)
    return Client(REMOTE_ADDR=ip or f"10.{n // 65536 % 256}.{n // 256 % 256}.{n % 256}", **kw)


def logged_in(u, ws=None, c=None):
    """Session as after a completed (MFA) login, with workspace selected."""
    c = c or client()
    c.force_login(u, backend="django.contrib.auth.backends.ModelBackend")
    s = c.session
    s["login_at"] = s["last_seen"] = time.time()
    if ws is not None:
        s["workspace_id"] = str(ws.pk)
    s.save()
    return c


def reauth(c):
    s = c.session
    s["reauth_at"] = time.time()
    s.save()


# ---------------------------------------------------------------- CSV fixtures (hand-written expected values)
CUST_DEFAULT = {"monthly_verified_income": "50000.00", "income_as_of_date": "2025-12-31", "unsecured_balance": "0.00",
                "monthly_debt_payment": "0.00"}
LOAN_DEFAULT = {"product": "PERSONAL_LOAN", "origination_date": "2025-12-15", "original_amount": "100000.00", "annual_rate": "0.05",
                "rate_type": "FIXED", "term_months": "36", "collateral_value": "", "collateral_valuation_date": "", "currency": "TWD"}
SNAP_DEFAULT = {"principal_balance": "100.00", "remaining_term_months": "30", "current_annual_rate": "0.05", "amount_due": "10.00",
                "amount_paid": "10.00", "dpd": "0", "account_state": "OPEN", "first_due_date": "", "payment_due_date": ""}
CSNAP_DEFAULT = {"verified_monthly_income": "50000.00", "unsecured_balance": "0.00", "monthly_debt_payment": "0.00",
                 "card_limit": "", "card_balance": ""}


def ck(i):
    return f"SYN-C{i:06d}"


def lk(i):
    return f"SYN-L{i:06d}"


def write_csvs(d: Path, customers, loans, snaps, csnaps=None):
    d.mkdir(parents=True, exist_ok=True)
    data = {
        "customers": [{**CUST_DEFAULT, **c} for c in customers],
        "loans": [{**LOAN_DEFAULT, **x} for x in loans],
        "monthly_snapshots": [{**SNAP_DEFAULT, **x} for x in snaps],
        "customer_monthly_snapshots": [{**CSNAP_DEFAULT, **x} for x in (csnaps or [])],
    }
    if not data["customer_monthly_snapshots"]:
        months = sorted({s["snapshot_month_end"] for s in data["monthly_snapshots"]})
        data["customer_monthly_snapshots"] = [{**CSNAP_DEFAULT, "customer_key": c["customer_key"], "snapshot_month_end": months[-1]}
                                              for c in data["customers"]]
    paths = {}
    for kind, rows in data.items():
        p = d / f"{kind}.csv"
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=header(kind), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        paths[kind] = p
    return paths


def publish(ws, tmp_path, customers, loans, snaps, csnaps=None, name=None):
    paths = write_csvs(tmp_path / secrets.token_hex(4), customers, loans, snaps, csnaps)
    return import_directory(ws.pk, name or uid("ds"), paths, "test")


def ctx_for(ds):
    from apps.analytics.engine import DatasetCtx
    return DatasetCtx.of(ds)


def in_ws(ws):
    return workspace_context(ws.pk)
