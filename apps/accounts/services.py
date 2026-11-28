import hashlib
import hmac
import secrets
from datetime import timedelta

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from .models import RateBucket, RecoveryCode, TotpDevice

TOTP_ISSUER = "CreditLens-LocalDemo"
_fernet = Fernet(settings.MFA_FERNET_KEY.encode())


# ---------------------------------------------------------------- TOTP (RFC 6238 via pyotp)
def create_totp(user, confirmed: bool = False) -> str:
    """Create/replace a TOTP device. Returns base32 secret to show ONCE to the operator."""
    secret = pyotp.random_base32(length=32)
    TotpDevice.objects.update_or_create(
        user=user, defaults={"secret_enc": _fernet.encrypt(secret.encode()).decode(), "confirmed": confirmed, "last_timestep": -1}
    )
    return secret


def provisioning_uri(user, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=user.username, issuer_name=TOTP_ISSUER)


def verify_totp(user, code: str) -> bool:
    """Accepts current +/-1 step; rejects any timestep <= last accepted (replay)."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return False
    with transaction.atomic():
        dev = TotpDevice.objects.select_for_update().filter(user=user).first()
        if dev is None:
            return False
        totp = pyotp.TOTP(_fernet.decrypt(dev.secret_enc.encode()).decode())
        now_step = int(timezone.now().timestamp()) // 30
        for step in (now_step - 1, now_step, now_step + 1):
            if hmac.compare_digest(totp.at(step * 30), code):
                if step <= dev.last_timestep:
                    return False  # replay
                dev.last_timestep = step
                dev.confirmed = True
                dev.save(update_fields=["last_timestep", "confirmed"])
                return True
    return False


def generate_recovery_codes(user, n: int = 8) -> list[str]:
    codes = [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}" for _ in range(n)]
    RecoveryCode.objects.filter(user=user).delete()
    RecoveryCode.objects.bulk_create([RecoveryCode(user=user, code_hash=make_password(c)) for c in codes])
    return codes


def use_recovery_code(user, code: str) -> bool:
    code = (code or "").strip().lower()
    if len(code) != 17:
        return False
    with transaction.atomic():
        for rc in RecoveryCode.objects.select_for_update().filter(user=user, used_at__isnull=True):
            if check_password(code, rc.code_hash):
                rc.used_at = timezone.now()
                rc.save(update_fields=["used_at"])
                return True
    return False


# ---------------------------------------------------------------- rate limiting
def keyed(kind: str, value: str) -> str:
    """Bucket keys never store raw usernames / IPs."""
    digest = hmac.new(settings.SECRET_KEY.encode(), f"{kind}|{value}".encode(), hashlib.sha256).hexdigest()[:40]
    return f"{kind}:{digest}"


def client_source(request) -> str:
    # REMOTE_ADDR only; X-Forwarded-For is never trusted (no trusted proxy configured).
    return request.META.get("REMOTE_ADDR", "unknown")


def rate_hit(kind: str, ident: str) -> tuple[bool, int]:
    """Fixed-window counter. Returns (allowed, retry_after_seconds)."""
    limit, window = settings.RATE_LIMITS[kind]
    key = keyed(kind, ident)
    now = timezone.now()
    with transaction.atomic():
        b, _ = RateBucket.objects.select_for_update().get_or_create(key=key, defaults={"window_start": now, "count": 0})
        if now - b.window_start >= timedelta(seconds=window):
            b.window_start, b.count = now, 0
        if b.count >= limit:
            retry = int(window - (now - b.window_start).total_seconds()) + 1
            return False, max(retry, 1)
        b.count += 1
        b.save()
    return True, 0


def login_blocked(kind: str, ident: str) -> int:
    b = RateBucket.objects.filter(key=keyed(kind, ident)).first()
    if b and b.blocked_until and b.blocked_until > timezone.now():
        return int((b.blocked_until - timezone.now()).total_seconds()) + 1
    return 0


def login_failure(kind: str, ident: str) -> None:
    """N failures per window => temporary block with exponential backoff (no permanent lock: avoids lockout DoS)."""
    limit, window = settings.RATE_LIMITS[kind]
    now = timezone.now()
    with transaction.atomic():
        b, _ = RateBucket.objects.select_for_update().get_or_create(key=keyed(kind, ident), defaults={"window_start": now, "count": 0})
        if now - b.window_start >= timedelta(seconds=window):
            b.window_start, b.count = now, 0
        b.count += 1
        if b.count >= limit:
            b.failures_streak += 1
            b.blocked_until = now + timedelta(seconds=min(window * 2 ** (b.failures_streak - 1), 3600))
            b.count = 0
            b.window_start = now
        b.save()


def login_success(kind: str, ident: str) -> None:
    RateBucket.objects.filter(key=keyed(kind, ident)).delete()
