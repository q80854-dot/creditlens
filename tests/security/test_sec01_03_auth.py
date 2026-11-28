import time

import pyotp
import pytest
from django.db import connection

from apps.accounts.models import Role
from apps.audit.models import AuditEvent
from tests import factories as F

pytestmark = pytest.mark.sec


def _login(c, username, password):
    return c.post("/login", {"username": username, "password": password})


def test_SEC01_password_stored_as_argon2id_no_plaintext():
    u = F.user()
    with connection.cursor() as cur:
        cur.execute("SELECT password FROM account_user WHERE id = %s", [u.pk])
        stored = cur.fetchone()[0]
    assert stored.startswith("argon2$argon2id$")
    assert F.PASSWORD not in stored


def test_SEC01_generic_error_no_account_enumeration():
    u = F.user()
    r1 = _login(F.client(), u.username, "wrong-password-xxxxxxxx")
    r2 = _login(F.client(), "no-such-user-" + F.uid(), "wrong-password-xxxxxxxx")
    assert r1.status_code == r2.status_code == 400
    assert "帳號或密碼錯誤" in r1.content.decode() and "帳號或密碼錯誤" in r2.content.decode()


def test_SEC01_login_throttle_blocks_even_correct_password():
    u = F.user()
    c = F.client()
    for _ in range(5):
        assert _login(c, u.username, "wrong-password-xxxxxxxx").status_code == 400
    r = _login(F.client(), u.username, F.PASSWORD)  # other source, same account -> still blocked
    assert r.status_code == 429 and int(r["Retry-After"]) > 0
    assert AuditEvent.objects.filter(action="auth.login_throttled").exists()


def test_SEC01_password_policy_rejects_short_and_common():
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError
    for pw in ["short-pass", "1q2w3e4r5t6y7u8i9o0p", "123456789012345678"]:
        with pytest.raises(ValidationError):
            validate_password(pw)
    validate_password("a long passphrase you can paste ✓ 2026")


def test_SEC02_mfa_required_before_any_resource():
    ws = F.workspace()
    u = F.user(Role.SECURITY_AUDITOR, ws)
    c = F.client()
    r = _login(c, u.username, F.PASSWORD)
    assert r.status_code == 302 and r["Location"] == "/login/mfa"
    assert "_auth_user_id" not in c.session
    for path in ["/security", "/portfolio", "/workspaces", "/api/v1/portfolio"]:
        assert c.get(path).status_code in (401, 302) and c.get(path).status_code != 200


def test_SEC02_wrong_otp_replay_and_recovery_single_use():
    ws = F.workspace()
    u = F.user(Role.SECURITY_AUDITOR, ws)
    totp = pyotp.TOTP(u.totp_secret)
    c = F.client()
    _login(c, u.username, F.PASSWORD)
    bad = "000000" if totp.now() != "000000" else "111111"
    assert c.post("/login/mfa", {"code": bad}).status_code == 400
    code = totp.now()
    assert c.post("/login/mfa", {"code": code})["Location"] == "/workspaces"
    c2 = F.client()
    _login(c2, u.username, F.PASSWORD)
    assert c2.post("/login/mfa", {"code": code}).status_code == 400          # replay of accepted code
    rc = u.recovery[0]
    assert c2.post("/login/mfa", {"code": rc})["Location"] == "/workspaces"
    c3 = F.client()
    _login(c3, u.username, F.PASSWORD)
    assert c3.post("/login/mfa", {"code": rc}).status_code == 400            # recovery code single use
    from apps.accounts.models import RecoveryCode
    assert all(x.code_hash.startswith("argon2") for x in RecoveryCode.objects.filter(user=u))


def test_SEC02_admin_without_mfa_cannot_log_in():
    from apps.accounts.models import User
    u = User.objects.create_user(F.uid("adm"), F.PASSWORD, is_system_admin=True)
    r = _login(F.client(), u.username, F.PASSWORD)
    assert r.status_code == 400 and "_auth_user_id" not in F.client().session


def test_SEC03_session_rotates_on_login_and_logout_revokes():
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.client()
    c.get("/login")
    c.session.save()
    before = c.session.session_key
    _login(c, u.username, F.PASSWORD)
    after = c.cookies["creditlens_session"].value
    assert after and after != before
    stolen = after
    c.post("/logout")
    c2 = F.client()
    c2.cookies["creditlens_session"] = stolen
    assert c2.get("/workspaces").status_code == 401


def test_SEC03_idle_and_absolute_timeout():
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    s = c.session
    s["last_seen"] = time.time() - 16 * 60
    s.save()
    r = c.get("/portfolio")
    assert r.status_code == 302 and "expired" in r["Location"]
    c = F.logged_in(u, ws)
    s = c.session
    s["login_at"] = time.time() - 8 * 3600 - 5
    s.save()
    assert c.get("/portfolio").status_code == 302


def test_SEC03_deactivation_and_role_change_revoke_sessions():
    ws = F.workspace()
    u = F.user(Role.ANALYST, ws)
    c = F.logged_in(u, ws)
    assert c.get("/workspaces").status_code == 200
    u.revoke_sessions()  # what role change does
    assert c.get("/workspaces").status_code == 401
    c = F.logged_in(u, ws)
    u.is_active = False
    u.save()
    assert c.get("/workspaces").status_code == 401


def test_SEC03_admin_role_change_via_ui_revokes_target_and_forbids_self():
    ws = F.workspace()
    admin = F.user(admin=True)
    target = F.user(Role.ANALYST, ws)
    tc = F.logged_in(target, ws)
    ac = F.logged_in(admin)
    F.reauth(ac)
    r = ac.post(f"/admin/accounts/{target.pk}/membership", {"workspace": ws.pk, "role": Role.RISK_REVIEWER, "reason": "transfer"})
    assert r.status_code == 302
    assert tc.get("/workspaces").status_code == 401
    r = ac.post(f"/admin/accounts/{admin.pk}/membership", {"workspace": ws.pk, "role": Role.ANALYST, "reason": "self"})
    assert r.status_code == 403
    ev = AuditEvent.objects.filter(action="account.role_changed", resource_id=str(target.pk)).first()
    assert ev.meta["old_role"] == "ANALYST" and ev.meta["new_role"] == "RISK_REVIEWER"


def test_SEC03_admin_actions_require_reauth():
    admin = F.user(admin=True)
    ac = F.logged_in(admin)
    r = ac.post("/admin/workspaces/create", {"name": "x-" + F.uid(), "reason": "test"})
    assert r.status_code == 302 and r["Location"].startswith("/reauth")
