"""Load the verification evidence summary produced in the development environment
(artifacts/security/evidence_summary.json) into this installation's security center.
Rows keep their ORIGINAL execution time and are explicitly labelled as imported — they are
not re-executed on this machine."""
import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.audit import service as audit
from apps.security.models import SecurityEvidence


class Command(BaseCommand):
    def handle(self, *a, **o):
        p = Path(settings.BASE_DIR) / "artifacts" / "security" / "evidence_summary.json"
        if not p.exists():
            self.stdout.write("no evidence summary bundled; security center will show NOT_RUN")
            return
        doc = json.loads(p.read_text(encoding="utf-8"))
        n = 0
        for e in doc["evidence"]:
            if SecurityEvidence.objects.filter(control_id=e["control"], executed_at=datetime.fromisoformat(e["executed_at"]),
                                               title=e["title"]).exists():
                continue
            SecurityEvidence.objects.create(
                control_id=e["control"], title=e["title"], status=e["status"], executed_at=datetime.fromisoformat(e["executed_at"]),
                tool_version=e["tool"][:120], command=e["cmd"][:300], sanitized_artifact_path=e.get("artifact", "")[:200],
                checksum=e.get("checksum", ""), commit=doc.get("commit", "")[:40],
                limitations=f"[匯入自開發環境驗證 {doc.get('generated_at', '')}，非本機重新執行] " + (e["limitations"] or ""))
            n += 1
        audit.record("security.evidence_imported", actor="system:seed", resource_type="security_evidence", meta={"rows": n})
        self.stdout.write(f"imported {n} evidence rows (labelled as imported)")
