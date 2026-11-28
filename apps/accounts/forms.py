from django import forms
from django.contrib.auth.password_validation import validate_password

from .models import Role, Workspace


class LoginForm(forms.Form):
    username = forms.CharField(max_length=64, label="帳號")
    password = forms.CharField(max_length=256, widget=forms.PasswordInput(render_value=False), label="密碼")


class MfaForm(forms.Form):
    code = forms.CharField(max_length=32, label="驗證碼（6 位數 TOTP 或復原碼）",
                           widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "text"}))


class ReauthForm(forms.Form):
    password = forms.CharField(max_length=256, widget=forms.PasswordInput, label="請再次輸入密碼")


class PasswordChangeForm(forms.Form):
    old_password = forms.CharField(max_length=256, widget=forms.PasswordInput, label="目前密碼")
    new_password = forms.CharField(max_length=256, widget=forms.PasswordInput, label="新密碼（至少 15 字元）")

    def __init__(self, user, *a, **kw):
        self.user = user
        super().__init__(*a, **kw)

    def clean_new_password(self):
        pw = self.cleaned_data["new_password"]
        validate_password(pw, self.user)
        return pw


ACCOUNT_TYPES = [("MEMBER", "工作區成員"), ("SYSTEM_ADMIN", "System Admin（不可讀取業務資料）")]


class CreateUserForm(forms.Form):
    username = forms.RegexField(regex=r"^[a-z][a-z0-9_.-]{2,40}$", max_length=41, label="帳號（小寫英數）")
    account_type = forms.ChoiceField(choices=ACCOUNT_TYPES, label="帳號類型")
    workspace = forms.ModelChoiceField(queryset=Workspace.objects.filter(status="ACTIVE"), required=False, label="工作區")
    role = forms.ChoiceField(choices=[("", "—")] + list(Role.choices), required=False, label="角色")
    reason = forms.CharField(max_length=200, label="異動理由")

    def clean(self):
        c = super().clean()
        if c.get("account_type") == "MEMBER" and (not c.get("workspace") or not c.get("role")):
            raise forms.ValidationError("工作區成員必須指定工作區與角色。")
        if c.get("account_type") == "SYSTEM_ADMIN" and (c.get("workspace") or c.get("role")):
            raise forms.ValidationError("System Admin 不可同時具有工作區業務角色（角色互斥）。")
        return c


class MembershipForm(forms.Form):
    workspace = forms.ModelChoiceField(queryset=Workspace.objects.filter(status="ACTIVE"), label="工作區")
    role = forms.ChoiceField(choices=list(Role.choices) + [("REMOVE", "停用此成員資格")], label="角色")
    reason = forms.CharField(max_length=200, label="異動理由")


class ReasonForm(forms.Form):
    reason = forms.CharField(max_length=200, label="異動理由")


class WorkspaceForm(forms.Form):
    name = forms.RegexField(regex=r"^[\w\- ]{3,60}$", max_length=60, label="工作區名稱")
    reason = forms.CharField(max_length=200, label="理由")
