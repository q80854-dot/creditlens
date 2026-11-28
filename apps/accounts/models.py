import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone
from django.utils.crypto import salted_hmac


class Role(models.TextChoices):
    ANALYST = "ANALYST", "Analyst"
    RISK_REVIEWER = "RISK_REVIEWER", "Risk Reviewer"
    SECURITY_AUDITOR = "SECURITY_AUDITOR", "Security Auditor"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, username, password, **extra):
        if not username:
            raise ValueError("username required")
        user = self.model(username=username, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    """Opaque UUID identity. No Django admin / permission superuser flags.

    is_system_admin: manages accounts & config only; has no business-data membership.
    auth_epoch: bumped on role change / deactivation / MFA reset -> all sessions revoked.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=True)
    is_system_admin = models.BooleanField(default=False)
    auth_epoch = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    password_changed_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS: list[str] = []
    objects = UserManager()

    class Meta:
        db_table = "account_user"

    @property
    def mfa_required(self) -> bool:
        if self.is_system_admin:
            return True
        return self.memberships.filter(active=True, role=Role.SECURITY_AUDITOR).exists()

    @property
    def mfa_enrolled(self) -> bool:
        return hasattr(self, "totp") and self.totp.confirmed

    def get_session_auth_hash(self):
        # Includes auth_epoch so a role/permission/status change invalidates every session.
        key_salt = "creditlens.accounts.User.get_session_auth_hash"
        return salted_hmac(key_salt, f"{self.password}|{self.auth_epoch}", algorithm="sha256").hexdigest()

    def revoke_sessions(self):
        self.auth_epoch = models.F("auth_epoch") + 1
        self.save(update_fields=["auth_epoch"])
        self.refresh_from_db(fields=["auth_epoch"])


class Workspace(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=16, default="ACTIVE", choices=[("ACTIVE", "ACTIVE"), ("DISABLED", "DISABLED")])
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "workspace"


class Membership(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=24, choices=Role.choices)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "membership"
        constraints = [models.UniqueConstraint(fields=["workspace", "user"], name="uniq_membership_ws_user")]


class TotpDevice(models.Model):
    """TOTP seed is Fernet-encrypted with a key held outside the DB (secrets/mfa_fernet_key).
    last_timestep blocks replay of an already-accepted code."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="totp")
    secret_enc = models.TextField()
    confirmed = models.BooleanField(default=False)
    last_timestep = models.BigIntegerField(default=-1)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "account_totp"


class RecoveryCode(models.Model):
    """Single-use recovery codes, stored as Argon2 hashes only."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=256)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "account_recovery_code"


class RateBucket(models.Model):
    """Fixed-window counters shared by all app processes (login throttle, API limits)."""

    key = models.CharField(max_length=128, primary_key=True)
    window_start = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)
    failures_streak = models.PositiveIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "rate_bucket"
