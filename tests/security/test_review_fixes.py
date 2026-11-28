"""Regression tests for findings of the internal code review (2026-11-28)."""
import uuid

from apps.accounts.models import Role
from apps.audit.models import AuditEvent
from apps.datasets.mapping import looks_personal
from tests import factories as F


def test_unknown_object_404_is_audited():
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    r = F.logged_in(u, ws).get(f"/datasets/imports/{uuid.uuid4()}")
    assert r.status_code == 404
    assert AuditEvent.objects.filter(action="access.denied", workspace_id=ws.pk, decision="DENY").exists()


def test_audit_summary_export_requires_reauth_and_reason():
    ws = F.workspace()
    c = F.logged_in(F.user(Role.SECURITY_AUDITOR, ws), ws)
    r = c.post("/security/audit/export", {"reason": "季度稽核抽查"})
    assert r.status_code == 302 and r["Location"].startswith("/reauth")
    F.reauth(c)
    assert c.post("/security/audit/export", {"reason": "x"}).status_code == 400
    r = c.post("/security/audit/export", {"reason": "季度稽核抽查"})
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    ev = AuditEvent.objects.filter(action="audit.summary_exported").latest("id")
    assert ev.meta["reason"] == "季度稽核抽查"


def test_admin_reauth_redirect_targets_a_get_page():
    c = F.logged_in(F.user(admin=True))
    r = c.post("/admin/workspaces/create", {"name": "x"})
    assert r.status_code == 302 and r["Location"] == "/reauth?next=/admin/accounts"


def test_content_pii_detection_has_no_false_positive_on_codes():
    for code in ["L100000001", "LN0912345678", "C200000003", "AZ12345678", "X1234567890"]:
        assert not looks_personal(code), code
    for pii in ["A123456789", "備註：請回電 0912345678", "0912-345-678", "a.b@example.com", "AC01234567"]:
        assert looks_personal(pii), pii


def test_roll_rate_api_hides_suppressed_totals(monkeypatch):
    from apps.analytics import engine as E
    from apps.core import api

    fake = {"matrix": [{"from": "CURRENT", "total": 7, "suppressed": True, "cells": {}},
                       {"from": "DPD_1_29", "total": 300, "suppressed": False, "cells": {}}],
            "cure": {"cured": 3, "denominator": 9, "suppressed": True}}
    monkeypatch.setattr(api, "_ctx", lambda request: object())
    monkeypatch.setattr(E, "roll_rate", lambda ctx, m, p: (fake, {}))
    monkeypatch.setattr(api, "_audit_query", lambda *a: None)
    ws = F.workspace()
    r = F.logged_in(F.user(Role.ANALYST, ws), ws).get("/api/v1/roll-rate")
    data = r.json()["data"]
    assert data["matrix"][0]["total"] is None and data["matrix"][1]["total"] == 300
    assert data["cure"]["cured"] is None and data["cure"]["denominator"] is None
