import hashlib
import subprocess  # nosec B404 - fixed git command only
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.audit import service as audit
from apps.security.models import SecurityEvidence


class Command(BaseCommand):
    help = "Record a security control evidence entry (status must come from an actually executed check)."

    def add_arguments(self, p):
        p.add_argument("--control", required=True)
        p.add_argument("--status", required=True, choices=["PASS", "FAIL", "NOT_RUN", "NA"])
        p.add_argument("--title", default="")
        p.add_argument("--artifact", default="")
        p.add_argument("--tool", default="")
        p.add_argument("--cmd", default="")
        p.add_argument("--exit-code", type=int, default=None)
        p.add_argument("--limitations", default="")

    def handle(self, *a, **o):
        if o["status"] in ("NOT_RUN", "NA") and not o["limitations"]:
            raise CommandError("NOT_RUN/NA requires --limitations (reason)")
        checksum = ""
        if o["artifact"]:
            p = (Path(settings.BASE_DIR) / o["artifact"]).resolve()
            if not str(p).startswith(str((Path(settings.BASE_DIR) / "artifacts").resolve())):
                raise CommandError("artifact must live under artifacts/ (sanitized evidence only)")
            checksum = hashlib.sha256(p.read_bytes()).hexdigest()
        try:
            commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=settings.BASE_DIR,  # nosec
                                    timeout=5).stdout.strip()
        except Exception:  # noqa: BLE001
            commit = ""
        e = SecurityEvidence.objects.create(control_id=o["control"], title=o["title"][:120], status=o["status"], executed_at=timezone.now(),
                                            tool_version=o["tool"][:120], command=o["cmd"][:300], exit_code=o["exit_code"],
                                            sanitized_artifact_path=o["artifact"][:200], checksum=checksum, limitations=o["limitations"],
                                            commit=commit)
        audit.record("security.evidence_recorded", actor="system:ci", resource_type="security_evidence", resource_id=str(e.pk),
                     meta={"control": o["control"], "status": o["status"]})
        self.stdout.write(f"{o['control']} {o['status']} recorded")
