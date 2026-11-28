import time

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect

from apps.audit import service as audit


class SessionPolicyMiddleware:
    """Idle (15 min) and absolute (8 h) session timeouts. Session-hash revocation (password,
    auth_epoch, is_active) is handled by django.contrib.auth on every request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = time.time()
            login_at = request.session.get("login_at", 0)
            last = request.session.get("last_seen", 0)
            reason = None
            if now - login_at > settings.SESSION_ABSOLUTE_SECONDS:
                reason = "SESSION_ABSOLUTE_TIMEOUT"
            elif now - last > settings.SESSION_IDLE_SECONDS:
                reason = "SESSION_IDLE_TIMEOUT"
            if reason:
                actor = str(request.user.pk)
                logout(request)
                try:
                    audit.record("auth.session_expired", actor=actor, resource_type="session", reason_code=reason)
                except audit.AuditWriteError:
                    pass
                if request.path.startswith("/api/"):
                    from apps.core.errors import error_response
                    return error_response(request, 401, reason, "工作階段已逾時，請重新登入。")
                return redirect("/login?expired=1")
            request.session["last_seen"] = now
        return self.get_response(request)
