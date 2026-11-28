"""Create demo workspaces/users and import synthetic datasets through the normal import pipeline.

Demo credentials are random, written ONLY to secrets/demo_credentials.json (mode 0600), never printed or logged.
"""
import json
import os
import secrets
import shutil
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts import services
from apps.accounts.models import Membership, Role, User, Workspace
from apps.audit import service as audit
from apps.datasets.importer import import_directory
from apps.datasets.models import Dataset
from apps.datasets.synthetic import generate

WS_A = "示範-消金風險研究"
WS_B = "示範-隔離工作區B"
USERS = [
    ("admin", None, None),
    ("analyst_a", WS_A, Role.ANALYST),
    ("reviewer_a", WS_A, Role.RISK_REVIEWER),
    ("auditor_a", WS_A, Role.SECURITY_AUDITOR),
    ("analyst_b", WS_B, Role.ANALYST),
]


class Command(BaseCommand):
    help = "Seed synthetic demo data (seed=42) and demo accounts"

    def add_arguments(self, parser):
        parser.add_argument("--customers", type=int, default=10_000)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--skip-users", action="store_true")

    def handle(self, *args, **opts):
        cred_path = settings.SECRETS_DIR / "demo_credentials.json"
        creds = json.loads(cred_path.read_text()) if cred_path.exists() else {}
        with transaction.atomic():
            ws = {n: Workspace.objects.get_or_create(name=n)[0] for n in (WS_A, WS_B)}
            if not opts["skip_users"]:
                for username, wsname, role in USERS:
                    if User.objects.filter(username=username).exists():
                        continue
                    pw = secrets.token_urlsafe(18)
                    u = User.objects.create_user(username, pw, is_system_admin=wsname is None)
                    if wsname:
                        Membership.objects.create(user=u, workspace=ws[wsname], role=role)
                    entry = {"password": pw, "workspace": wsname, "role": role or "SYSTEM_ADMIN"}
                    if u.mfa_required:
                        entry["totp_secret"] = services.create_totp(u, confirmed=True)
                        entry["recovery_codes"] = services.generate_recovery_codes(u)
                    creds[username] = entry
                    audit.record("account.created", actor="system:seed", resource_type="user", resource_id=str(u.pk),
                                 meta={"new_role": entry["role"]})
        tmp = cred_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(creds, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, cred_path)   # atomic; works even if an earlier file was made read-only
        self.stdout.write("demo credentials -> secrets/demo_credentials.json (0600, not printed)")

        for wsname, n, extra, seed, name in [(WS_A, opts["customers"], opts["customers"] // 5, opts["seed"], "synthetic-portfolio"),
                                             (WS_B, 1000, 200, 7, "synthetic-portfolio-b")]:
            tmp = Path(settings.STAGING_DIR) / f"seed-{uuid.uuid4().hex}"
            try:
                paths = generate(tmp, n_customers=n, extra_loans=extra, seed=seed)
                ds = import_directory(ws[wsname].pk, name, paths, "system:seed", seed=seed)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)  # temp CSVs removed immediately
            self.stdout.write(f"{wsname}: dataset v{ds.version} sha256={ds.sha256[:12]} rows={ds.row_count} as_of={ds.as_of_date}")
        from django.core.management import call_command
        call_command("load_evidence", stdout=self.stdout)
        _ = Dataset
