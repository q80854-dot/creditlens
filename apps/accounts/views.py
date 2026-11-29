import secrets
import time
import uuid

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.audit import service as audit
from apps.core.errors import AppError, error_response

from . import services
from .authz import admin_view, authenticated, public
from .forms import (CreateUserForm, LoginForm, MembershipForm, MfaForm, PasswordChangeForm, ReasonForm,
                    ReauthForm, WorkspaceForm)
from .models import Membership, Role, User, Workspace

GENERIC_LOGIN_ERROR = "帳號或密碼錯誤，或暫時無法登入。"
PRE_MFA_TTL = 300


def _throttled(request, username):
    return max(services.login_blocked("login_account", username.lower()),
               services.login_blocked("login_source", services.client_source(request)))


def _fail(request, username, reason):
    services.login_failure("login_account", username.lower())
    services.login_failure("login_source", services.client_source(request))
    audit.record("auth.login_failed", actor="anonymous", resource_type="session", decision="DENY",
                 outcome="FAILURE", reason_code=reason)


def _complete_login(request, user, method):
    request.session.pop("pre_mfa", None)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")  # rotates session key
    now = time.time()
    request.session["login_at"] = now
    request.session["last_seen"] = now
    services.login_success("login_account", user.username.lower())
    audit.record("auth.login_success", actor=user, resource_type="session", meta={"mfa": method})


@require_http_methods(["GET", "POST"])
@public
def login_view(request):
    if request.user.is_authenticated:
        return redirect("/workspaces")
    form = LoginForm(request.POST or None)
    error = None
    if request.method == "POST":
        if not form.is_valid():
            error = GENERIC_LOGIN_ERROR
        else:
            username = form.cleaned_data["username"]
            retry = _throttled(request, username)
            if retry:
                audit.record("auth.login_throttled", resource_type="session", decision="DENY", outcome="FAILURE",
                             reason_code="THROTTLED")
                resp = render(request, "accounts/login.html", {"form": LoginForm(), "error": "嘗試次數過多，請稍後再試。"}, status=429)
                resp["Retry-After"] = str(retry)
                return resp
            user = authenticate(request, username=username, password=form.cleaned_data["password"])
            if user is None:
                _fail(request, username, "BAD_CREDENTIALS")
                error = GENERIC_LOGIN_ERROR
            elif user.mfa_enrolled:
                request.session.cycle_key()
                request.session["pre_mfa"] = {"uid": str(user.pk), "ts": time.time()}
                return redirect("/login/mfa")
            elif user.mfa_required:
                _fail(request, username, "MFA_NOT_ENROLLED")
                error = "此帳號必須使用 MFA，但尚未完成設定，請洽系統管理者。"
            else:
                _complete_login(request, user, "none")
                return redirect("/workspaces")
    status = 400 if error else 200
    return render(request, "accounts/login.html", {"form": form if not error else LoginForm(), "error": error,
                                                   "expired": request.GET.get("expired")}, status=status)


@require_http_methods(["GET", "POST"])
@public
def login_mfa_view(request):
    pre = request.session.get("pre_mfa")
    if not pre or time.time() - pre.get("ts", 0) > PRE_MFA_TTL:
        request.session.pop("pre_mfa", None)
        return redirect("/login")
    user = User.objects.filter(pk=pre["uid"], is_active=True).first()
    if user is None:
        request.session.flush()
        return redirect("/login")
    form = MfaForm(request.POST or None)
    error = None
    if request.method == "POST":
        retry = _throttled(request, user.username)
        if retry:
            resp = render(request, "accounts/mfa.html", {"form": MfaForm(), "error": "嘗試次數過多，請稍後再試。"}, status=429)
            resp["Retry-After"] = str(retry)
            return resp
        code = form.data.get("code", "") if form.is_valid() else ""
        if form.is_valid() and services.verify_totp(user, code):
            _complete_login(request, user, "totp")
            return redirect("/workspaces")
        if form.is_valid() and services.use_recovery_code(user, code):
            _complete_login(request, user, "recovery_code")
            audit.record("auth.recovery_code_used", actor=user, resource_type="user", resource_id=str(user.pk))
            return redirect("/workspaces")
        _fail(request, user.username, "BAD_OTP")
        error = "驗證碼錯誤或已使用過。"
    return render(request, "accounts/mfa.html", {"form": MfaForm(), "error": error}, status=400 if error else 200)


@require_POST
@public
def logout_view(request):
    if request.user.is_authenticated:
        actor = str(request.user.pk)
        logout(request)  # flushes the session server-side
        audit.record("auth.logout", actor=actor, resource_type="session")
    return redirect("/login")


def _safe_next(request, default="/workspaces"):
    nxt = request.GET.get("next") or request.POST.get("next") or default
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts=set(), require_https=False) or not nxt.startswith("/"):
        return default
    return nxt


@require_http_methods(["GET", "POST"])
@authenticated
def reauth_view(request):
    form = ReauthForm(request.POST or None)
    error = None
    if request.method == "POST":
        retry = _throttled(request, request.user.username)
        if not retry and form.is_valid() and request.user.check_password(form.cleaned_data["password"]):
            request.session["reauth_at"] = time.time()
            audit.record("auth.reauth", actor=request.user, resource_type="session")
            return redirect(_safe_next(request))
        if not retry:
            _fail(request, request.user.username, "REAUTH_FAILED")
        error = "密碼錯誤或嘗試次數過多。"
    return render(request, "accounts/reauth.html", {"form": ReauthForm(), "error": error, "next": _safe_next(request)},
                  status=400 if error else 200)


@require_http_methods(["GET", "POST"])
@authenticated
def workspace_select(request):
    memberships = (Membership.objects.select_related("workspace")
                   .filter(user=request.user, active=True, workspace__status="ACTIVE").order_by("workspace__name"))
    if request.method == "POST":
        try:
            ws = uuid.UUID(request.POST.get("workspace_id", ""))
        except ValueError:
            return error_response(request, 400, "BAD_WORKSPACE")
        m = memberships.filter(workspace_id=ws).first()
        if m is None:
            audit.record("access.denied", actor=request.user, resource_type="workspace", resource_id=str(ws),
                         decision="DENY", outcome="FAILURE", reason_code="NOT_MEMBER")
            return error_response(request, 404, "NOT_FOUND")
        request.session.cycle_key()  # privilege context change
        request.session.pop("reauth_at", None)   # re-authentication is per workspace context, never carried over
        for k in ("map_upload", "map_form", "map_error", "map_errors_full", "map_check", "map_done"):
            request.session.pop(k, None)          # import-assistant state belongs to the previous workspace
        request.session["workspace_id"] = str(ws)
        request.session.pop("dataset_id", None)
        audit.record("workspace.selected", actor=request.user, workspace_id=ws, resource_type="workspace", resource_id=str(ws))
        return redirect("/security" if m.role == Role.SECURITY_AUDITOR else "/portfolio")
    if request.user.is_system_admin:
        return redirect("/admin/accounts")
    return render(request, "accounts/workspaces.html", {"memberships": memberships})


@require_http_methods(["GET", "POST"])
@authenticated
def password_change(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and _throttled(request, request.user.username):
        # same throttle as login/reauth: a hijacked session must not become an unlimited password oracle
        form.add_error(None, "嘗試次數過多，請稍後再試。")
        return render(request, "accounts/password.html", {"form": form}, status=429)
    if request.method == "POST" and form.is_valid():
        if not request.user.check_password(form.cleaned_data["old_password"]):
            _fail(request, request.user.username, "PASSWORD_CHANGE_OLD_INVALID")
            form.add_error("old_password", "目前密碼不正確。")
        else:
            request.user.set_password(form.cleaned_data["new_password"])
            request.user.password_changed_at = timezone.now()
            request.user.save()
            update_session_auth_hash(request, request.user)  # other sessions are invalidated
            request.session.cycle_key()
            audit.record("account.password_changed", actor=request.user, resource_type="user", resource_id=str(request.user.pk))
            return render(request, "accounts/password_done.html")
    return render(request, "accounts/password.html", {"form": form})


@require_http_methods(["GET", "POST"])
@authenticated
def mfa_enroll(request):
    """Self-service TOTP enrolment for any role (mandatory roles are provisioned by an admin)."""
    user = request.user
    if user.mfa_enrolled:
        return render(request, "accounts/mfa_enroll.html", {"enrolled": True})
    if request.method == "POST":
        if services.verify_totp(user, request.POST.get("code", "")):
            codes = services.generate_recovery_codes(user)
            user.revoke_sessions()
            update_session_auth_hash(request, user)
            audit.record("account.mfa_enrolled", actor=user, resource_type="user", resource_id=str(user.pk))
            return render(request, "accounts/mfa_enroll.html", {"enrolled": True, "codes": codes})
        return render(request, "accounts/mfa_enroll.html", {"error": "驗證碼錯誤，請重新產生。"}, status=400)
    secret = services.create_totp(user, confirmed=False)
    return render(request, "accounts/mfa_enroll.html", {"secret": secret, "uri": services.provisioning_uri(user, secret)})


# ------------------------------------------------------------------ System Admin
def _one_time_password() -> str:
    return secrets.token_urlsafe(18)  # 24 chars, shown once, never logged


@require_http_methods(["GET"])
@admin_view()
def admin_accounts(request):
    users = User.objects.order_by("username").prefetch_related("memberships__workspace")
    return render(request, "accounts/admin_accounts.html", {
        "users": users, "create_form": CreateUserForm(), "workspace_form": WorkspaceForm(),
        "workspaces": Workspace.objects.order_by("name")})


@require_POST
@admin_view(reauth=True)
def admin_create_user(request):
    form = CreateUserForm(request.POST)
    if not form.is_valid():
        raise AppError(400, "INVALID_FORM", "輸入不正確：" + "；".join(e for errs in form.errors.values() for e in errs))
    c = form.cleaned_data
    if User.objects.filter(username=c["username"]).exists():
        raise AppError(409, "USERNAME_TAKEN", "帳號已存在。")
    pw = _one_time_password()
    user = User.objects.create_user(c["username"], pw, is_system_admin=c["account_type"] == "SYSTEM_ADMIN")
    if c["account_type"] == "MEMBER":
        Membership.objects.create(user=user, workspace=c["workspace"], role=c["role"])
    secret = uri = codes = None
    if user.mfa_required:
        secret = services.create_totp(user, confirmed=True)
        uri = services.provisioning_uri(user, secret)
        codes = services.generate_recovery_codes(user)
    audit.record("account.created", actor=request.user, workspace_id=c["workspace"].pk if c.get("workspace") else None,
                 resource_type="user", resource_id=str(user.pk),
                 meta={"new_role": c["role"] or "SYSTEM_ADMIN", "reason_given": True})
    return render(request, "accounts/admin_created.html", {"new_user": user, "password": pw, "secret": secret, "uri": uri, "codes": codes})


@require_POST
@admin_view(reauth=True)
def admin_set_active(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    form = ReasonForm(request.POST)
    if not form.is_valid():
        raise AppError(400, "REASON_REQUIRED", "必須填寫異動理由。")
    if target.pk == request.user.pk:
        raise AppError(403, "SELF_MODIFICATION_FORBIDDEN", "不可變更自己的帳號狀態。")
    activate = request.POST.get("active") == "1"
    old = target.is_active
    target.is_active = activate
    target.save(update_fields=["is_active"])
    target.revoke_sessions()
    audit.record("account.status_changed", actor=request.user, resource_type="user", resource_id=str(target.pk),
                 meta={"old_active": old, "new_active": activate, "reason_given": True})
    return redirect("/admin/accounts")


@require_POST
@admin_view(reauth=True)
def admin_set_membership(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    form = MembershipForm(request.POST)
    if not form.is_valid():
        raise AppError(400, "INVALID_FORM", "必須選擇工作區、角色並填寫理由。")
    if target.pk == request.user.pk:
        raise AppError(403, "SELF_MODIFICATION_FORBIDDEN", "不可變更自己的權限（禁止自行提權）。")
    if target.is_system_admin:
        raise AppError(409, "ROLE_CONFLICT", "System Admin 不可具有工作區業務角色（角色互斥）。")
    ws, role = form.cleaned_data["workspace"], form.cleaned_data["role"]
    m = Membership.objects.filter(user=target, workspace=ws).first()
    old_role = m.role if m and m.active else None
    if role == "REMOVE":
        if m:
            m.active = False
            m.save(update_fields=["active"])
        new_role = None
    else:
        if m:
            m.role, m.active = role, True
            m.save(update_fields=["role", "active"])
        else:
            Membership.objects.create(user=target, workspace=ws, role=role)
        new_role = role
    target.revoke_sessions()
    if new_role == Role.SECURITY_AUDITOR and not target.mfa_enrolled:
        pass  # login will be refused until an admin provisions MFA via /admin/accounts/<id>/mfa-reset
    audit.record("account.role_changed", actor=request.user, workspace_id=ws.pk, resource_type="user",
                 resource_id=str(target.pk), meta={"old_role": old_role or "NONE", "new_role": new_role or "NONE", "reason_given": True})
    return redirect("/admin/accounts")


@require_POST
@admin_view(reauth=True)
def admin_reset_mfa(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    if not ReasonForm(request.POST).is_valid():
        raise AppError(400, "REASON_REQUIRED", "必須填寫異動理由。")
    if target.pk == request.user.pk:
        raise AppError(403, "SELF_MODIFICATION_FORBIDDEN", "不可重設自己的 MFA。")
    secret = services.create_totp(target, confirmed=True)
    codes = services.generate_recovery_codes(target)
    target.revoke_sessions()
    audit.record("account.mfa_reset", actor=request.user, resource_type="user", resource_id=str(target.pk), meta={"reason_given": True})
    return render(request, "accounts/admin_created.html", {"new_user": target, "password": None, "secret": secret,  # nosec B105 - template flag, not a credential
                                                           "uri": services.provisioning_uri(target, secret), "codes": codes})


@require_POST
@admin_view(reauth=True)
def admin_create_workspace(request):
    form = WorkspaceForm(request.POST)
    if not form.is_valid():
        raise AppError(400, "INVALID_FORM", "工作區名稱或理由不正確。")
    if Workspace.objects.filter(name=form.cleaned_data["name"]).exists():
        raise AppError(409, "WORKSPACE_EXISTS", "工作區已存在。")
    ws = Workspace.objects.create(name=form.cleaned_data["name"])
    audit.record("workspace.created", actor=request.user, workspace_id=ws.pk, resource_type="workspace", resource_id=str(ws.pk))
    return redirect("/admin/accounts")


_ = settings  # keep import for patching in tests
