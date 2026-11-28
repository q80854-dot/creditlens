#!/usr/bin/env python3
"""Generate local-only random secrets into ./secrets (mode 0600). Never prints values."""
import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = Path(os.environ.get("CREDITLENS_SECRETS_DIR", ROOT / "secrets"))
FILES = {
    "django_secret_key": lambda: secrets.token_urlsafe(64),
    "mfa_fernet_key": lambda: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    "db_owner_password": lambda: secrets.token_urlsafe(32),
    "db_app_password": lambda: secrets.token_urlsafe(32),
    "db_ro_password": lambda: secrets.token_urlsafe(32),
    "db_backup_password": lambda: secrets.token_urlsafe(32),
}


def main() -> int:
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    os.chmod(SECRETS, 0o700)
    for name, gen in FILES.items():
        p = SECRETS / name
        if p.exists():
            continue
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(gen())
        print(f"created secrets/{name} (0600)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
