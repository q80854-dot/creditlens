#!/usr/bin/env python
"""Prepare an isolated E2E fixture in the TEST database: workspace, 3 users (auditor with TOTP),
and a small synthetic CSV set. Writes credentials to the given path with mode 0600 (scratch only)."""
import json
import os
import secrets
import sys
import time
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_test")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import django  # noqa: E402

django.setup()
from apps.accounts import services  # noqa: E402
from apps.accounts.models import Membership, Role, User, Workspace  # noqa: E402
from apps.datasets.synthetic import generate  # noqa: E402

from apps.accounts.models import RateBucket  # noqa: E402

# test DB only: earlier brute-force/load runs legitimately blocked 127.0.0.1; start E2E from a clean throttle state
RateBucket.objects.filter(key__startswith="login_source:").delete()
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
ws = Workspace.objects.create(name=f"e2e-{int(time.time())}")
creds = {"workspace": ws.name}
for key, role in [("analyst", Role.ANALYST), ("reviewer", Role.RISK_REVIEWER), ("auditor", Role.SECURITY_AUDITOR)]:
    pw = secrets.token_urlsafe(18)
    u = User.objects.create_user(f"e2e_{key}_{ws.pk.hex[:6]}", pw)
    Membership.objects.create(user=u, workspace=ws, role=role)
    creds[key] = {"username": u.username, "password": pw}
    if u.mfa_required:
        creds[key]["totp"] = services.create_totp(u, confirmed=True)
paths = generate(out / "csv", n_customers=1500, extra_loans=300, seed=42)
creds["csv"] = {k: str(v) for k, v in paths.items()}
f = out / "e2e.json"
fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as fh:
    json.dump(creds, fh)
print(f)
