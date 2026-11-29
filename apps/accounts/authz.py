"""Server-side authorization. Every view uses exactly one of these decorators (enforced by
tests/security/test_route_matrix.py which walks the URLconf)."""
import functools
import time
import uuid

from django.conf import settings
from django.db import transaction
from django.http import Http404

from apps.audit import service as audit
from apps.audit.service import AuditWriteError
from apps.core.db import workspace_context
from apps.core.errors import AppError, error_response

from . import services
from .models import Membership, Role

ANALYST, REVIEWER, AUDITOR = Role.ANALYST, Role.RISK_REVIEWER, Role.SECURITY_AUDITOR
BUSINESS_ROLES = (ANALYST, REVIEWER)


def _deny(request, status, code, action, workspace_id=None):
    try:
        audit.record(action, actor=request.user, workspace_id=workspace_id, resource_type="route",
                     resource_id=request.resolver_match.url_name if request.resolver_match else "",
                     decision="DENY", outcome="FAILURE", reason_code=code)
    except AuditWriteError:
        return error_response(request, 503, "AUDIT_UNAVAILABLE")
    return error_response(request, status, code)


def _authenticated(request) -> bool:
    return request.user.is_authenticated and request.user.is_active


def public(view):
    view.authz = "public"
    return view


def authenticated(view):
    @functools.wraps(view)
    def wrapper(request, *a, **kw):
        if not _authenticated(request):
            return _deny(request, 401, "AUTH_REQUIRED", "access.denied")
        return view(request, *a, **kw)

    wrapper.authz = "authenticated"
    return wrapper


def _rate(request, kind):
    ok, retry = services.rate_hit(kind, str(request.user.pk))
    if not ok:
        resp = _deny(request, 429, f"RATE_LIMIT_{kind.upper()}", "rate.limited", request.session.get("workspace_id"))
        resp["Retry-After"] = str(retry)
        return resp
    return None


def membership_for(request, roles):
    ws = request.session.get("workspace_id")
    if not ws:
        return None, "NO_WORKSPACE"
    try:
        ws_uuid = uuid.UUID(ws)
    except ValueError:
        return None, "NO_WORKSPACE"
    m = (Membership.objects.select_related("workspace")
         .filter(user=request.user, workspace_id=ws_uuid, active=True, workspace__status="ACTIVE").first())
    if m is None:
        return None, "NOT_MEMBER"
    if m.role not in roles:
        return m, "ROLE_FORBIDDEN"
    return m, None


def workspace_view(roles=BUSINESS_ROLES, rate="read", reauth=False):
    """Authenticated + active + membership in the session's workspace with an allowed role.
    Runs the view inside a transaction with the RLS workspace context set."""

    def deco(view):
        @functools.wraps(view)
        def wrapper(request, *a, **kw):
            if not _authenticated(request):
                return _deny(request, 401, "AUTH_REQUIRED", "access.denied")
            if request.user.is_system_admin:
                return _deny(request, 403, "ADMIN_NO_BUSINESS_DATA", "access.denied")
            m, err = membership_for(request, roles)
            if err == "NO_WORKSPACE" or err == "NOT_MEMBER":
                if request.path.startswith("/api/"):
                    return _deny(request, 403, err, "access.denied")
                from django.shortcuts import redirect
                return redirect("/workspaces")
            if err:
                return _deny(request, 403, err, "access.denied", m.workspace_id)
            if rate:
                limited = _rate(request, rate)
                if limited:
                    return limited
            if reauth and time.time() - request.session.get("reauth_at", 0) > settings.REAUTH_SECONDS:
                if request.path.startswith("/api/"):
                    return error_response(request, 401, "REAUTH_REQUIRED", "此操作需要重新驗證密碼。")
                from urllib.parse import quote

                from django.shortcuts import redirect
                nxt = request.POST.get("next") if request.method == "POST" else request.path
                return redirect(f"/reauth?next={quote(nxt or '/workspaces')}")
            request.membership = m
            request.workspace = m.workspace
            try:
                with workspace_context(m.workspace_id):
                    return view(request, *a, **kw)
            except AppError as e:
                if e.status in (403, 404):
                    return _deny(request, e.status, e.code, "access.denied", m.workspace_id)
                try:   # the view's transaction was rolled back: record the rejection now, outside it
                    audit.record("request.rejected", actor=request.user, workspace_id=m.workspace_id, resource_type="route",
                                 resource_id=request.resolver_match.url_name if request.resolver_match else "",
                                 decision="DENY", outcome="FAILURE", reason_code=e.code)
                except AuditWriteError:
                    return error_response(request, 503, "AUDIT_UNAVAILABLE")
                return error_response(request, e.status, e.code, e.message, e.retry_after)
            except Http404:   # get_object_or_404 on another workspace's id (or unknown id): audited like any denial
                return _deny(request, 404, "NOT_FOUND", "access.denied", m.workspace_id)
            except AuditWriteError:
                return error_response(request, 503, "AUDIT_UNAVAILABLE")

        wrapper.authz = f"workspace:{','.join(roles)}"
        return wrapper

    return deco


def admin_view(reauth=False):
    def deco(view):
        @functools.wraps(view)
        def wrapper(request, *a, **kw):
            if not _authenticated(request):
                return _deny(request, 401, "AUTH_REQUIRED", "access.denied")
            if not request.user.is_system_admin:
                return _deny(request, 403, "ADMIN_REQUIRED", "access.denied")
            if request.method == "POST":
                limited = _rate(request, "admin_write")
                if limited:
                    return limited
            if reauth and request.method == "POST" and time.time() - request.session.get("reauth_at", 0) > settings.REAUTH_SECONDS:
                from django.shortcuts import redirect
                return redirect("/reauth?next=/admin/accounts")   # POST-only endpoints cannot be a GET redirect target
            try:
                with transaction.atomic():
                    return view(request, *a, **kw)
            except AppError as e:
                return error_response(request, e.status, e.code, e.message)
            except Http404:
                return _deny(request, 404, "NOT_FOUND", "access.denied")
            except AuditWriteError:
                return error_response(request, 503, "AUDIT_UNAVAILABLE")

        wrapper.authz = "admin"
        return wrapper

    return deco


def auditor_scope(user) -> list:
    return list(Membership.objects.filter(user=user, role=AUDITOR, active=True, workspace__status="ACTIVE")
                .values_list("workspace_id", flat=True))


def security_view(allow_admin=True):
    """Security Auditor (scoped to their auditor workspaces) or System Admin (evidence only)."""

    def deco(view):
        @functools.wraps(view)
        def wrapper(request, *a, **kw):
            if not _authenticated(request):
                return _deny(request, 401, "AUTH_REQUIRED", "access.denied")
            scope = auditor_scope(request.user)
            if not scope and not (allow_admin and request.user.is_system_admin):
                return _deny(request, 403, "AUDITOR_REQUIRED", "access.denied")
            limited = _rate(request, "read")
            if limited:
                return limited
            request.auditor_scope = scope
            try:
                return view(request, *a, **kw)
            except AppError as e:
                return error_response(request, e.status, e.code, e.message)
            except Http404:
                return _deny(request, 404, "NOT_FOUND", "access.denied")
            except AuditWriteError:
                return error_response(request, 503, "AUDIT_UNAVAILABLE")

        wrapper.authz = "security"
        return wrapper

    return deco
